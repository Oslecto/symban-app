from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.boards.gateways import board_field_gateway, board_gateway, column_gateway
from apps.tasks.domain.board_versions import BoardVersion, fingerprint
from apps.tasks.domain.field_chips import face_state
from apps.tasks.gateways import activity_gateway, approval_gateway, task_gateway
from apps.tasks.usecases._stalled import layout_stalled
from core.user_action import user_action


@user_action("get_board_version")
def execute(
    workspace_id: int, board_id: int, since: int | None = None, exclude: Actor | None = None
) -> BoardVersion:
    """The board's version (K38): it changes whenever anything the board
    page shows changes, so a client that already has this version has
    nothing to re-render. Derived from state that every change already
    moves: the board and its columns, where each task sits, the timeline
    of its tasks (titles, assignees, agent statuses, comments, approvals,
    archive), the workspace's open approval requests (the 'Waiting on
    you' counter), which cards are stalled (K70), which time alone
    changes, and the fields shown on the card with, while one is a date,
    the local day (K257.4). A change in another workspace never moves it.

    With `since` (a cursor from an earlier call), also counts the
    timeline entries after it not written by `exclude`. Read-only, so it
    takes no actor.

    `attention_version` (K291) moves only with a timeline entry on the
    board's tasks by someone other than an agent: a person (a card
    created, edited, moved or archived, a comment, an answered approval)
    or an integration (a card or comment from Sentry, say), so a watcher
    can wake its agent on what needs its attention alone. A change with no entry (renaming the board or a
    column, reordering) does not move it.

    Shared by the board's live updates and the MCP `get_board_version`
    tool. Raises BoardNotFound, also for a board of another workspace.
    """
    board = board_gateway.get_board(workspace_id, board_id)
    columns = tuple(
        (c.pk, c.position, c.name, c.is_trigger) for c in column_gateway.list_columns(board.pk)
    )
    timeline = activity_gateway.board_summary(board.pk)
    cursor = timeline.newest
    layout = task_gateway.board_layout(board.pk)
    now = timezone.now()
    # Time alone makes a card stalled, with no row written (K70). Archived
    # tasks (no position) are not on the board.
    stalled_ids = tuple(
        task_id
        for task_id, _, position, last_activity_at, working in layout
        if position is not None and layout_stalled(working, last_activity_at, now)
    )
    version = fingerprint(
        board.name,
        columns,
        tuple((task_id, column_id, position) for task_id, column_id, position, _, _ in layout),
        timeline.entries,
        cursor,
        tuple(approval_gateway.open_ids(workspace_id)),
        stalled_ids,
        face_state(board_field_gateway.list_fields(board.pk), timezone.localdate(now)),
    )
    changes = 0 if since is None else activity_gateway.count_after(board.pk, since, exclude)
    attention_version = fingerprint(timeline.attention_entries, timeline.attention_newest)
    return BoardVersion(
        version=version, cursor=cursor, changes=changes, attention_version=attention_version
    )

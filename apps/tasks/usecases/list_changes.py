from django.utils.timezone import now

from apps.boards.gateways import board_gateway
from apps.tasks.domain.changes import ChangesPage, settled_count
from apps.tasks.gateways import activity_gateway
from apps.tasks.usecases._timeline import change
from core.user_action import user_action


@user_action("list_changes")
def execute(workspace_id: int, board_id: int, since: int, limit: int) -> ChangesPage:
    """The changes feed (K66): up to `limit` timeline entries of the
    board's tasks (archived ones too) after the entry `since`, oldest
    first, each with its task as it is now. Read-only, so it takes no
    actor.

    The returned cursor moves only past the leading entries older than the
    settling window (domain/changes.py): younger ones are listed now and
    again on the next call. Raises BoardNotFound, also for a board of
    another workspace. Only MCP reads it (`list_changes`).
    """
    board = board_gateway.get_board(workspace_id, board_id)
    # One more than asked: whether it exists is `has_more`.
    rows = activity_gateway.list_after(board.pk, since, limit + 1)
    changes = tuple(change(row) for row in rows[:limit])
    settled = settled_count([c.entry.created_at for c in changes], now())
    return ChangesPage(
        board_id=board.pk,
        board_name=board.name,
        changes=changes,
        cursor=changes[settled - 1].entry.id if settled else since,
        has_more=len(rows) > limit,
    )

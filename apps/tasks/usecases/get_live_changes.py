from apps.agents.domain.actors import Actor
from apps.boards.gateways import board_gateway
from apps.tasks.domain.announcements import LiveChanges, announcement, changed_task_ids
from apps.tasks.domain.changes import MAX_CHANGES_LIMIT
from apps.tasks.gateways import activity_gateway
from apps.tasks.usecases._timeline import change
from core.user_action import user_action


@user_action("list_changes")
def execute(
    workspace_id: int, board_id: int, since: int, exclude: Actor, seen: int | None = None
) -> LiveChanges:
    """What others changed on the open board, leaving out what `exclude`
    (the person looking) did: the sentence its live region reads out for
    the timeline entries after `since`, the last announcement (K39), and
    the cards to outline for those after `seen`, the page's last look
    (K40; none without it). Read-only, so it takes no actor.

    One read from the older cursor serves both. Only the oldest
    MAX_CHANGES_LIMIT entries are read (an approval request or a card past
    them is counted, not named); the count covers them all. Agents read
    the same changes with the MCP `list_changes` tool. Raises
    BoardNotFound, also for a board of another workspace.
    """
    board = board_gateway.get_board(workspace_id, board_id)
    start = since if seen is None else min(since, seen)
    changes = [
        change(row)
        for row in activity_gateway.list_after(board.pk, start, MAX_CHANGES_LIMIT, exclude)
    ]
    total = activity_gateway.count_after(board.pk, since, exclude)
    return LiveChanges(
        announcement=announcement([c for c in changes if c.entry.id > since], total),
        task_ids=()
        if seen is None
        else changed_task_ids([c for c in changes if c.entry.id > seen]),
    )

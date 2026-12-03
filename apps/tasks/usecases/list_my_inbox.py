from django.utils.timezone import now

from apps.boards.gateways import board_gateway
from apps.tasks.domain.changes import SETTLING_WINDOW, settled_count
from apps.tasks.domain.inbox import InboxPage
from apps.tasks.gateways import activity_gateway
from apps.tasks.usecases._timeline import change
from apps.tasks.usecases.list_answered import check_agent
from core.user_action import user_action


@user_action("list_my_inbox")
def execute(
    workspace_id: int, agent_id: int, *, since: int | None, limit: int, board_id: int | None = None
) -> InboxPage:
    """An agent's inbox (K165, domain/inbox.py): up to `limit` timeline
    entries after the entry `since`, across the workspace, that others
    wrote and concern `agent_id`, oldest first, each with its task as it is
    now. Read-only, so it takes no actor.

    Without `since` it lists nothing and returns the cursor of the newest
    settled entry: an agent starts from now, not from its whole history
    (`since` 0 reads that). The cursor moves only past entries older than
    the settling window, as the changes feed's (list_changes).

    With `board_id`, only the entries of that board's tasks (K350).

    Raises WaitingAgentNotFound, also for another workspace's agent, and
    BoardNotFound, also for another workspace's board. Only MCP reads it
    (`list_my_inbox`).
    """
    check_agent(workspace_id, agent_id)
    if board_id is not None:
        board_gateway.get_board(workspace_id, board_id)
    if since is None:
        newest = activity_gateway.newest_id_until(workspace_id, now() - SETTLING_WINDOW)
        return InboxPage(items=(), cursor=newest, has_more=False)
    # One more than asked: whether it exists is `has_more`.
    rows = activity_gateway.list_for_agent(workspace_id, agent_id, since, limit + 1, board_id)
    items = tuple(change(row) for row in rows[:limit])
    settled = settled_count([item.entry.created_at for item in items], now())
    return InboxPage(
        items=items,
        cursor=items[settled - 1].entry.id if settled else since,
        has_more=len(rows) > limit,
    )

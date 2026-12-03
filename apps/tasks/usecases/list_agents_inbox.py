from django.utils.timezone import now

from apps.agents.gateways import agent_gateway
from apps.boards.gateways import board_gateway
from apps.tasks.domain.changes import SETTLING_WINDOW, settled_count
from apps.tasks.domain.inbox import AgentsInboxPage, InboxEntry, interested_agents
from apps.tasks.gateways import activity_gateway, assignee_gateway
from apps.tasks.usecases._timeline import change
from core.user_action import user_action


@user_action("list_my_inbox")
def execute(workspace_id: int, board_id: int, *, since: int | None, limit: int) -> AgentsInboxPage:
    """Every agent's inbox on one board (K350, domain/inbox.py), for its
    coordinator to delegate: up to `limit` timeline entries of the board's
    tasks after the entry `since`, oldest first, each once with the board's
    agents it concerns. One board only, never the workspace: a coordinator
    never sees another board's items (the owner, K350). Read-only, so it takes
    no actor.

    The cursor, the settling window and `has_more` are list_my_inbox's,
    counted over the entries read: one that concerned only its author is
    left out, and the cursor moves past it all the same. The queries do
    not grow with the number of agents.

    Raises BoardNotFound, also for a board of another workspace. Only MCP
    reads it (`list_my_inbox` with `all_agents`).
    """
    board = board_gateway.get_board(workspace_id, board_id)
    if since is None:
        newest = activity_gateway.newest_id_until(workspace_id, now() - SETTLING_WINDOW)
        return AgentsInboxPage(entries=(), cursor=newest, has_more=False)
    # One more than asked: whether it exists is `has_more`.
    rows = activity_gateway.list_for_agents(board.pk, since, limit + 1)
    changes = [change(row) for row in rows[:limit]]
    assigned = assignee_gateway.agent_ids_by_task([c.task.id for c in changes])
    board_agents = frozenset(
        agent.pk
        for agent in agent_gateway.list_agents(workspace_id, board.pk, include_archived=True)
    )
    entries = []
    for item in changes:
        task_agents = assigned.get(item.task.id, frozenset())
        for_agents = interested_agents(item.entry, task_agents, board_agents)
        if for_agents:
            entries.append(InboxEntry(change=item, for_agents=for_agents))
    settled = settled_count([c.entry.created_at for c in changes], now())
    return AgentsInboxPage(
        entries=tuple(entries),
        cursor=changes[settled - 1].entry.id if settled else since,
        has_more=len(rows) > limit,
    )

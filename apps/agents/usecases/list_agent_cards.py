from apps.agents.domain.entities import AgentCard
from apps.agents.domain.webhooks import secret_prefix
from apps.agents.gateways import agent_gateway, token_gateway
from apps.tasks.gateways import approval_gateway, assignee_gateway
from core.user_action import user_action

# (prefix, last used) of an agent without a working token.
_NO_TOKEN = (None, None)


@user_action("list_agents")
def execute(workspace_id: int) -> list[AgentCard]:
    """The workspace's agents, by name, each with the prefix of its working
    MCP token and when that token was last used. Read-only, so it takes no actor.

    For the agents page (#25), which only people use: tokens are managed in
    the UI only (ADR-001, Exceptions), so no MCP tool exposes this.

    Archived agents too (K109.3), with when: the page lists them apart, to
    restore. Each card counts what archiving it would release, for the
    Archive confirmation; MCP agents read the same in get_board.
    """
    agents = agent_gateway.list_agents(workspace_id, include_archived=True)
    ids = [agent.pk for agent in agents]
    tokens = token_gateway.active_tokens(ids)
    open_tasks = assignee_gateway.open_task_counts(ids)
    open_requests = approval_gateway.open_counts_by_agent(ids)
    return [
        AgentCard(
            id=a.pk,
            name=a.name,
            color=a.color,
            token_prefix=tokens.get(a.pk, _NO_TOKEN)[0],
            token_last_used_at=tokens.get(a.pk, _NO_TOKEN)[1],
            webhook_url=a.webhook_url,
            webhook_secret_prefix=secret_prefix(a.webhook_secret) if a.webhook_secret else None,
            has_webhook_authorization=bool(a.webhook_authorization),
            board_id=a.board_id,
            board_name=a.board.name,
            archived_at=a.archived_at,
            open_task_count=open_tasks.get(a.pk, 0),
            open_request_count=open_requests.get(a.pk, 0),
            image_id=a.image_id,
        )
        for a in agents
    ]

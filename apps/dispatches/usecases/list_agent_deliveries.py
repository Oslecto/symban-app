from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.gateways import agent_gateway
from apps.dispatches.domain.summaries import DeliverySummary
from apps.dispatches.usecases import list_deliveries


def execute(
    workspace_id: int,
    agent_id: int,
    task_id: int | None = None,
    limit: int = list_deliveries.DEFAULT_LIMIT,
) -> list[DeliverySummary]:
    """The deliveries of one agent of the workspace, newest first: the MCP
    `list_deliveries` tool (K203.3), for any credential. The agent id comes
    from the caller, so it is checked against the workspace first; an agent
    of another workspace reads like a missing one and lists nothing.

    Raises AgentNotFound.
    """
    if agent_gateway.find_agent_in_workspace(workspace_id, agent_id) is None:
        raise AgentNotFound()
    return list_deliveries.execute(agent_id, task_id=task_id, limit=limit)

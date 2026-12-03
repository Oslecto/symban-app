from apps.dispatches.domain.summaries import DeliverySummary
from apps.dispatches.gateways import delivery_gateway
from apps.dispatches.usecases._summaries import summarize

DEFAULT_LIMIT = 20
MAX_LIMIT = 100


def execute(
    agent_id: int, task_id: int | None = None, limit: int = DEFAULT_LIMIT
) -> list[DeliverySummary]:
    """The agent's deliveries, newest first, optionally of one task.
    Read-only, and unchecked: the agent id must already be known to belong
    to the caller's workspace (list_agent_deliveries checks it for the MCP
    tool). `limit` is capped at MAX_LIMIT."""
    rows = delivery_gateway.list_for_agent(agent_id, task_id, min(limit, MAX_LIMIT))
    return [summarize(row) for row in rows]

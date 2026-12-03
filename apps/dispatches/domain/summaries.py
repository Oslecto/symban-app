from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class DeliverySummary:
    """How one dispatch went, for the agents page and the MCP
    `list_deliveries` tool: what helps debug a delivery, without the payload
    or the agent's webhook URL."""

    dispatch_id: str
    event: str
    task_id: int | None
    status: str
    attempts: int
    last_status_code: int | None
    last_error: str
    created_at: datetime
    next_attempt_at: datetime | None
    delivered_at: datetime | None


@dataclass(frozen=True)
class AgentDelivery:
    """An agent's newest delivery on one task, for the task modal's Webhook
    section and the MCP `get_task` tool."""

    agent_id: int
    agent_name: str
    delivery: DeliverySummary

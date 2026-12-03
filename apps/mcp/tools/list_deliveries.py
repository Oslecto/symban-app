from datetime import datetime

from apps.dispatches.domain.summaries import DeliverySummary
from apps.dispatches.usecases import list_agent_deliveries, list_deliveries
from apps.mcp.agent import McpSession
from apps.mcp.tools.agent_json import AGENT_ID_PROPERTY, agent_errors
from apps.mcp.tools.base import JSONObject, SessionTool, ToolError

# A workspace token (or OAuth) names no agent, so it has no "own" deliveries
# to default to (K203.3).
NEEDS_AN_AGENT = "Give agent_id: a workspace token names no agent (list_agents)."


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat()


def delivery_json(delivery: DeliverySummary) -> JSONObject:
    return {
        "dispatch_id": delivery.dispatch_id,
        "event": delivery.event,
        "task_id": delivery.task_id,
        "status": delivery.status,
        "attempts": delivery.attempts,
        "last_status_code": delivery.last_status_code,
        "last_error": delivery.last_error,
        "created_at": _iso(delivery.created_at),
        "next_attempt_at": _iso(delivery.next_attempt_at),
        "delivered_at": _iso(delivery.delivered_at),
    }


def _list_deliveries(session: McpSession, arguments: JSONObject) -> JSONObject:
    agent_id = arguments.get("agent_id")
    if agent_id is None:
        if session.agent is None:
            raise ToolError(NEEDS_AN_AGENT)
        agent_id = session.agent.id
    with agent_errors(agent_id):
        deliveries = list_agent_deliveries.execute(
            session.auth.workspace_id,
            agent_id,
            task_id=arguments.get("task_id"),
            limit=arguments.get("limit", list_deliveries.DEFAULT_LIMIT),
        )
    return {"deliveries": [delivery_json(delivery) for delivery in deliveries]}


TOOL = SessionTool(
    name="list_deliveries",
    description=(
        "An agent's webhook deliveries, newest first, with status and last error; task_id "
        "for one task. agent_id defaults to an agent token's own agent."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "agent_id": AGENT_ID_PROPERTY,
            "task_id": {"type": "integer", "minimum": 1},
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": list_deliveries.MAX_LIMIT,
                "description": f"Default {list_deliveries.DEFAULT_LIMIT}.",
            },
        },
        "additionalProperties": False,
    },
    handler=_list_deliveries,
)

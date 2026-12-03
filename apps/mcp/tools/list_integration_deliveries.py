from typing import TYPE_CHECKING

from apps.integrations.usecases import count_blocked_sendings, list_integration_deliveries
from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.integration_json import INTEGRATION_ERRORS, INTEGRATION_ID_PROPERTY
from apps.mcp.tools.ports import domain_errors_as_tool_errors

if TYPE_CHECKING:
    from apps.integrations.models import IntegrationDelivery


def _delivery_json(delivery: "IntegrationDelivery") -> JSONObject:
    """What a delivery did, never what it carried (ADR-002, item 4): no
    body, no extracted fields, no headers."""
    task = delivery.task
    return {
        "id": delivery.pk,
        "status": delivery.status,
        "effect": delivery.effect or None,
        "reason": delivery.reason,
        "task": None if task is None else {"id": task.pk, "key": task.key, "title": task.title},
        "replays": delivery.replays,
        "created_at": delivery.created_at.isoformat(),
        "applied_at": None if delivery.applied_at is None else delivery.applied_at.isoformat(),
    }


def _list(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors(INTEGRATION_ERRORS):
        deliveries = list_integration_deliveries.execute(
            scope.workspace_id,
            arguments["integration_id"],
            arguments.get("limit", list_integration_deliveries.DEFAULT_LIMIT),
        )
        blocked = count_blocked_sendings.execute(scope.workspace_id, arguments["integration_id"])
    return {
        "deliveries": [_delivery_json(delivery) for delivery in deliveries],
        "blocked_last_24h": (
            None if blocked is None else {reason.value: count for reason, count in blocked.items()}
        ),
    }


TOOL = ReadTool(
    name="list_integration_deliveries",
    description=(
        "An integration's deliveries of the last 7 days, newest first: status, reason, "
        "effect, task, replays; never the body. A form adds blocked_last_24h."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "integration_id": INTEGRATION_ID_PROPERTY,
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 100,
                "description": "How many of the newest (50 when omitted).",
            },
        },
        "required": ["integration_id"],
        "additionalProperties": False,
    },
    handler=_list,
)

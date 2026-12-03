from typing import Protocol

from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.ports import (
    DomainErrors,
    answered_by_json,
    domain_errors_as_tool_errors,
    options_json,
    to_json,
)
from apps.tasks.domain.answered import ApprovalDetails
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import get_approval_request as get_approval_request_use_case


class GetApprovalRequest(Protocol):
    """One approval request of the workspace, in any state. Raises the same
    domain error for a missing one and for one of another workspace."""

    def __call__(self, workspace_id: int, request_id: int) -> ApprovalDetails: ...


INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {"request_id": {"type": "integer", "minimum": 1}},
    "required": ["request_id"],
    "additionalProperties": False,
}


def _details_json(request: ApprovalDetails) -> JSONObject:
    """The keys approve, reply and request_approval return, with who
    answered by name, and when it was asked and answered (K67), and the
    person asked (K413)."""
    return {
        "id": request.id,
        "task_id": request.task_id,
        "task_key": request.task_key,
        "agent_id": request.agent_id,
        "question": request.question,
        "action_label": request.action_label,
        "state": request.state,
        "answer": request.answer,
        "answered_by": answered_by_json(request.answered_by),
        "created_at": request.created_at.isoformat(),
        "answered_at": request.answered_at.isoformat() if request.answered_at else None,
        "options": options_json(request.options),
        "multiple": request.multiple,
        "choices": list(request.choices),
        "to": to_json(request.to),
    }


def build(get_approval_request: GetApprovalRequest, domain_errors: DomainErrors) -> ReadTool:
    """The tool over any GetApprovalRequest: the real use case below, a fake
    in the unit tests."""

    def handler(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
        with domain_errors_as_tool_errors(domain_errors):
            request = get_approval_request(scope.workspace_id, arguments["request_id"])
        return {"approval_request": _details_json(request)}

    return ReadTool(
        name="get_approval_request",
        description=(
            "An approval request and its state: open, approved, replied, superseded (asked "
            "again on the task) or withdrawn (its agent was archived)."
        ),
        input_schema=INPUT_SCHEMA,
        handler=handler,
    )


TOOL = build(get_approval_request_use_case.execute, (TaskError,))

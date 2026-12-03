from typing import TYPE_CHECKING, Protocol

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import AgentError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import (
    ApprovalRecord,
    DomainErrors,
    approval_json,
    domain_errors_as_tool_errors,
)
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import request_approval as request_approval_use_case

if TYPE_CHECKING:
    from apps.tasks.models import ApprovalRequest


class RequestApproval(Protocol):
    """Ask a human on a task of the workspace, as the agent (#22; the call's
    `as_agent` since K31.2). A new
    request supersedes the task's open one.

    Idempotent per (agent_id, event_id): a replay answers with the request
    the first call opened and supersedes nothing (CLAUDE.md, "Idempotency").
    Raises domain errors for a blank question, a long label, an invalid
    event_id, a task outside the workspace or a `to_person_id` who could
    not answer it (K413).
    """

    def __call__(
        self,
        agent_id: int,
        workspace_id: int,
        task_id: int,
        question: str,
        action_label: str | None,
        event_id: str,
        options: list[str] | None,
        multiple: bool,
        to_person_id: int | None,
    ) -> ApprovalRecord: ...


INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1},
        "question": {"type": "string", "minLength": 1},
        "action_label": {
            "type": "string",
            "description": "Text of the approve button, e.g. 'Send'. Defaults to 'Approve'.",
        },
        "options": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Labels to pick from, first recommended; keys A, B…",
        },
        "multiple": {"type": "boolean", "description": "Allow picking several."},
        "to_person_id": {
            "type": "integer",
            "minimum": 1,
            "description": "Ask only this person (list_people); default anyone.",
        },
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["task_id", "question", "event_id"],
    "additionalProperties": False,
}


def build(request_approval: RequestApproval, domain_errors: DomainErrors) -> WriteTool:
    """The tool over any RequestApproval: the real use case below, a fake in
    the unit tests."""

    def handler(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
        with domain_errors_as_tool_errors(domain_errors):
            request = request_approval(
                agent.id,
                agent.workspace_id,
                arguments["task_id"],
                arguments["question"],
                arguments.get("action_label"),
                arguments["event_id"],
                arguments.get("options"),
                arguments.get("multiple", False),
                arguments.get("to_person_id"),
            )
        return {"approval_request": approval_json(request)}

    return WriteTool(
        name="request_approval",
        description=(
            "Ask a human on a task: the card shows Waiting on you until answered. Asking "
            "again supersedes the open request. Poll get_approval_request; answered_by says "
            "who."
        ),
        input_schema=with_as_agent(INPUT_SCHEMA),
        handler=handler,
    )


def _request_approval(
    agent_id: int,
    workspace_id: int,
    task_id: int,
    question: str,
    action_label: str | None,
    event_id: str,
    options: list[str] | None,
    multiple: bool,
    to_person_id: int | None,
) -> "ApprovalRequest":
    return request_approval_use_case.execute(
        Actor.agent(agent_id),
        workspace_id,
        task_id,
        question,
        action_label,
        event_id,
        options=options,
        multiple=multiple,
        to_person_id=to_person_id,
    )


TOOL = build(_request_approval, (TaskError, AgentError))

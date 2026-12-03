from typing import TYPE_CHECKING, Protocol

from apps.agents.domain.actors import Actor
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import (
    ApprovalRecord,
    DomainErrors,
    approval_json,
    domain_errors_as_tool_errors,
)
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import answer_approval

if TYPE_CHECKING:
    from apps.tasks.models import ApprovalRequest


class Approve(Protocol):
    """Approve an open request as the agent (#23), optionally with a note
    and, on a request with options (K269), the chosen keys; none given is
    the recommended one. A request already answered comes back as it is
    (compare and set), so a retry is safe."""

    def __call__(
        self,
        agent_id: int,
        workspace_id: int,
        request_id: int,
        text: str | None,
        choices: list[str] | None,
    ) -> ApprovalRecord: ...


INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "request_id": {"type": "integer", "minimum": 1},
        "text": {"type": "string", "description": "Optional note sent with the approval."},
        "choices": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Option keys (A, B…); default A.",
        },
    },
    "required": ["request_id"],
    "additionalProperties": False,
}


def build(approve: Approve, domain_errors: DomainErrors) -> WriteTool:
    """The tool over any Approve: the real use case below, a fake in
    the unit tests."""

    def handler(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
        with domain_errors_as_tool_errors(domain_errors):
            request = approve(
                agent.id,
                agent.workspace_id,
                arguments["request_id"],
                arguments.get("text"),
                arguments.get("choices"),
            )
        return {"approval_request": approval_json(request)}

    return WriteTool(
        name="approve",
        description=(
            "Approve another agent's open request, with an optional note. First answer wins;"
            " a superseded request is an error."
        ),
        input_schema=with_as_agent(INPUT_SCHEMA),
        handler=handler,
    )


def _approve(
    agent_id: int,
    workspace_id: int,
    request_id: int,
    text: str | None,
    choices: list[str] | None,
) -> "ApprovalRequest":
    return answer_approval.execute(
        Actor.agent(agent_id), workspace_id, request_id, True, text, choices
    )


TOOL = build(_approve, (TaskError,))

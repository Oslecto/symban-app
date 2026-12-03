from typing import TYPE_CHECKING

from apps.agents.domain.actors import Actor
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import (
    AnswerApproval,
    DomainErrors,
    approval_json,
    domain_errors_as_tool_errors,
)
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import answer_approval

if TYPE_CHECKING:
    from apps.tasks.models import ApprovalRequest

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "request_id": {"type": "integer", "minimum": 1},
        "text": {"type": "string", "minLength": 1},
    },
    "required": ["request_id", "text"],
    "additionalProperties": False,
}


def build(reply: AnswerApproval, domain_errors: DomainErrors) -> WriteTool:
    """The tool over any AnswerApproval: the real use case below, a fake in
    the unit tests."""

    def handler(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
        with domain_errors_as_tool_errors(domain_errors):
            request = reply(
                agent.id, agent.workspace_id, arguments["request_id"], arguments["text"]
            )
        return {"approval_request": approval_json(request)}

    return WriteTool(
        name="reply",
        description=(
            "Answer another agent's open request with text instead of approving. First "
            "answer wins; a superseded request is an error."
        ),
        input_schema=with_as_agent(INPUT_SCHEMA),
        handler=handler,
    )


def _reply(
    agent_id: int, workspace_id: int, request_id: int, text: str | None
) -> "ApprovalRequest":
    return answer_approval.execute(Actor.agent(agent_id), workspace_id, request_id, False, text)


TOOL = build(_reply, (TaskError,))

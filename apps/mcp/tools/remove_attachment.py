from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.attachment_json import (
    ATTACHMENT_ID_PROPERTY,
    attachment_id_argument,
    attachment_json,
)
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import remove_attachment

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "attachment_id": ATTACHMENT_ID_PROPERTY,
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["attachment_id", "event_id"],
    "additionalProperties": False,
}


def _remove_attachment(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    # The same use case as the task modal's Remove (ADR-001, K85.3).
    attachment_id = attachment_id_argument(arguments)
    with domain_errors_as_tool_errors((TaskError, AgentError)):
        attachment = remove_attachment.execute(
            agent.workspace_id,
            attachment_id,
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return {"attachment": attachment_json(attachment)}


TOOL = WriteTool(
    name="remove_attachment",
    description=(
        "Remove an attachment, as you: its url stops working; the timeline keeps a removal entry."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_remove_attachment,
)

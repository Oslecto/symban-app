from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.tasks.domain.activity import MAX_COMMENT_LENGTH
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.domain.timeline import entry_json
from apps.tasks.usecases import add_comment

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1},
        "text": {
            "type": "string",
            "minLength": 1,
            "description": f"Free text, up to {MAX_COMMENT_LENGTH} characters; line breaks are kept.",
        },
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["task_id", "text", "event_id"],
    "additionalProperties": False,
}


def _add_comment(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    # The same use case as the task modal's comment box (ADR-001).
    with domain_errors_as_tool_errors((TaskError, AgentError)):
        entry = add_comment.execute(
            agent.workspace_id,
            arguments["task_id"],
            arguments["text"],
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return {"activity": entry_json(entry)}


TOOL = WriteTool(
    name="add_comment",
    description=(
        "Post a comment on a task, as you: how people and agents talk on a task."
        " Mention: @[Name](agent:ID) or @[Name](person:ID)."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_add_comment,
)

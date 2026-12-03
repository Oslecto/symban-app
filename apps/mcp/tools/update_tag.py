from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.boards.domain.exceptions import BoardError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import domain_errors_as_tool_errors, tag_json
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import update_tag

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "tag_id": {"type": "integer", "minimum": 1},
        "name": {
            "type": "string",
            "description": "New name. Leave it out to keep the current one.",
        },
        "color": {
            "type": "string",
            "description": "New palette key. Leave it out to keep the current one.",
        },
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["tag_id", "event_id"],
    "additionalProperties": False,
}


def _update_tag(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((TaskError, BoardError, AgentError)):
        tag = update_tag.execute(
            agent.workspace_id,
            arguments["tag_id"],
            arguments.get("name"),
            arguments.get("color"),
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return {"tag": tag_json(tag)}


TOOL = WriteTool(
    name="update_tag",
    description=(
        "Rename or recolour a tag (name, color or both), on every task with it. Errors: "
        "those of create_tag, Tag not found."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_update_tag,
)

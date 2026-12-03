from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.boards.domain.exceptions import BoardError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import domain_errors_as_tool_errors, tag_json
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import create_tag

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "board_id": {"type": "integer", "minimum": 1},
        "name": {
            "type": "string",
            "description": "1-32 characters. Trimmed; inner whitespace is collapsed.",
        },
        "color": {
            "type": "string",
            "description": (
                "violet, red, amber, green, teal, blue, indigo, pink, orange or slate."
            ),
        },
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["board_id", "name", "color", "event_id"],
    "additionalProperties": False,
}


def _create_tag(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((TaskError, BoardError, AgentError)):
        tag = create_tag.execute(
            agent.workspace_id,
            arguments["board_id"],
            arguments["name"],
            arguments["color"],
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return {"tag": tag_json(tag)}


TOOL = WriteTool(
    name="create_tag",
    description=(
        "Create a tag on a board: name unique there, ignoring case; at most 50 tags. Errors:"
        " duplicate_name, invalid_color, empty_name, name_too_long, board_tag_limit."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_create_tag,
)

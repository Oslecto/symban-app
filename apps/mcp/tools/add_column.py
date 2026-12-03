from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.boards.domain.exceptions import BoardError
from apps.boards.usecases import add_column
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import column_json, domain_errors_as_tool_errors


def _add_column(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((BoardError, AgentError)):
        column = add_column.execute(
            agent.workspace_id,
            arguments["board_id"],
            arguments["name"],
            agent_event(agent.id, arguments["event_id"]),
            actor=Actor.agent(agent.id),
        )
    return {"column": column_json(column)}


TOOL = WriteTool(
    name="add_column",
    description="Add a column at the right end of a board.",
    input_schema=with_as_agent(
        {
            "type": "object",
            "properties": {
                "board_id": {"type": "integer", "minimum": 1, "description": "From list_boards."},
                "name": {"type": "string", "minLength": 1},
                "event_id": EVENT_ID_PROPERTY,
            },
            "required": ["board_id", "name", "event_id"],
            "additionalProperties": False,
        }
    ),
    handler=_add_column,
)

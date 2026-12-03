from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.entities import AgentColor, AgentData
from apps.agents.domain.events import keyed_event
from apps.agents.domain.exceptions import AgentError
from apps.agents.usecases import create_agent
from apps.boards.domain.exceptions import BoardError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import (
    EVENT_ID_PROPERTY,
    JSONObject,
    WorkspaceWriteTool,
    with_optional_as_agent,
)
from apps.mcp.tools.ports import domain_errors_as_tool_errors


def _create_agent(
    agent: AuthenticatedAgent | None, auth: AuthContext, arguments: JSONObject
) -> JSONObject:
    agent_id = None if agent is None else agent.id
    with domain_errors_as_tool_errors((AgentError, BoardError)):
        created = create_agent.execute(
            auth.workspace_id,
            AgentData(name=arguments["name"], color=arguments["color"]),
            keyed_event(agent_id, auth, arguments["event_id"]),
            actor=None if agent_id is None else Actor.agent(agent_id),
            credential=auth,
            board_id=arguments.get("board_id"),
        )
    # Only what list_agents and whoami already show: never a token, a webhook
    # URL, its Authorization value or its signing secret (ADR-001, Exceptions).
    board = {"id": created.board_id, "name": created.board.name}
    return {
        "agent": {"id": created.id, "name": created.name, "color": created.color, "board": board}
    }


TOOL = WorkspaceWriteTool(
    name="create_agent",
    description=(
        "Create an agent on board_id or the acting agent's board (else the oldest). No MCP "
        "token or webhook: a person sets those up in the UI."
    ),
    input_schema=with_optional_as_agent(
        {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Unique on its board, ignoring case. At most 40 characters.",
                },
                "board_id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "The board it belongs to (list_boards). Omit it for yours.",
                },
                "color": {
                    "type": "string",
                    "enum": [color.value for color in AgentColor],
                    "description": "The agent's color on cards and chips.",
                },
                "event_id": EVENT_ID_PROPERTY,
            },
            "required": ["name", "color", "event_id"],
            "additionalProperties": False,
        }
    ),
    handler=_create_agent,
)

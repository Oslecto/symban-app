from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.events import keyed_event
from apps.agents.domain.exceptions import AgentError
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardError
from apps.boards.domain.templates import BOARD_TEMPLATES
from apps.boards.usecases import create_board, list_columns
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import (
    EVENT_ID_PROPERTY,
    JSONObject,
    WorkspaceWriteTool,
    with_optional_as_agent,
)
from apps.mcp.tools.ports import column_json, domain_errors_as_tool_errors


def _create_board(
    agent: AuthenticatedAgent | None, auth: AuthContext, arguments: JSONObject
) -> JSONObject:
    agent_id = None if agent is None else agent.id
    with domain_errors_as_tool_errors((BoardError, AgentError)):
        board = create_board.execute(
            auth.workspace_id,
            BoardData(
                name=arguments["name"],
                template=arguments["template"],
                key_prefix=arguments.get("key_prefix", ""),
            ),
            keyed_event(agent_id, auth, arguments["event_id"]),
            actor=None if agent_id is None else Actor.agent(agent_id),
            credential=auth,
        )
        columns = list_columns.execute(auth.workspace_id, board.id)
    return {
        "board": {
            "id": board.id,
            "name": board.name,
            "key_prefix": board.key_prefix,
            "columns": [column_json(column) for column in columns],
        }
    }


TOOL = WorkspaceWriteTool(
    name="create_board",
    description=(
        "Create a board, private to the person behind your connection (an agent token cannot). "
        "Its page opens it to others. template: first columns (list_board_templates). key_prefix: card keys, fixed."
    ),
    input_schema=with_optional_as_agent(
        {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Unique in the workspace.",
                },
                "template": {"type": "string", "enum": [t.key for t in BOARD_TEMPLATES]},
                "key_prefix": {
                    "type": "string",
                    "description": (
                        "1-5 letters A-Z (SEC: SEC1, SEC2...). Default: the name's initial."
                    ),
                },
                "event_id": EVENT_ID_PROPERTY,
            },
            "required": ["name", "template", "event_id"],
            "additionalProperties": False,
        }
    ),
    handler=_create_board,
)

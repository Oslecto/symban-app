from apps.agents.usecases import check_reach, list_agents
from apps.boards.domain.exceptions import BoardError
from apps.mcp.agent import McpSession
from apps.mcp.tools.agent_json import image_url
from apps.mcp.tools.base import JSONObject, SessionTool
from apps.mcp.tools.ports import domain_errors_as_tool_errors


def _list_agents(session: McpSession, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((BoardError,)):
        agents = list_agents.execute(
            session.auth.workspace_id,
            arguments.get("board_id"),
            include_archived=arguments.get("include_archived", False),
            within=check_reach.board_ids(session.auth.viewer),
        )
    return {
        "agents": [
            {
                "id": other.id,
                "name": other.name,
                "board": {"id": other.board_id, "name": other.board.name},
                "archived_at": (
                    None if other.archived_at is None else other.archived_at.isoformat()
                ),
                "image_url": image_url(other),
            }
            for other in agents
        ]
    }


TOOL = SessionTool(
    name="list_agents",
    description=(
        "Agents by name, with their board; board_id for one board. An agent works only on "
        "its board's tasks. Archived ones with include_archived."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "board_id": {
                "type": "integer",
                "minimum": 1,
                "description": "Only the agents of this board (list_boards).",
            },
            "include_archived": {
                "type": "boolean",
                "description": "Also list archived agents. False when left out.",
            },
        },
        "additionalProperties": False,
    },
    handler=_list_agents,
)

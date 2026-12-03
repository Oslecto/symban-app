from apps.boards.domain.board_rows import BoardRow
from apps.boards.usecases import list_board_rows
from apps.mcp.agent import McpSession
from apps.mcp.tools.base import JSONObject, SessionTool


def _board(row: BoardRow) -> JSONObject:
    return {
        "id": row.id,
        "name": row.name,
        "archived": row.archived,
        "visibility": row.visibility.value,
        "team": None if row.team is None else {"id": row.team.id, "name": row.team.name},
        "people_count": row.people_count,
        "your_access": row.your_access.value,
    }


def _list_boards(session: McpSession, arguments: JSONObject) -> JSONObject:
    rows = list_board_rows.execute(session.auth.viewer, archived=arguments.get("archived", False))
    return {"boards": [_board(row) for row in rows]}


TOOL = SessionTool(
    name="list_boards",
    description=(
        "Your workspace's active boards by name (archived: true, only the archived), each with"
        " visibility, team, people_count and your_access (why you open it)."
    ),
    input_schema={
        "type": "object",
        "properties": {"archived": {"type": "boolean"}},
        "additionalProperties": False,
    },
    handler=_list_boards,
)

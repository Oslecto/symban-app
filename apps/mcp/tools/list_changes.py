from apps.boards.domain.exceptions import BoardError
from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.tasks.domain.changes import DEFAULT_CHANGES_LIMIT, MAX_CHANGES_LIMIT, change_json
from apps.tasks.usecases import list_changes


def _list_changes(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((BoardError,)):
        page = list_changes.execute(
            scope.workspace_id,
            arguments["board_id"],
            arguments["since"],
            arguments.get("limit", DEFAULT_CHANGES_LIMIT),
        )
    return {
        "board": {"id": page.board_id, "name": page.board_name},
        "changes": [change_json(change) for change in page.changes],
        "cursor": page.cursor,
        "has_more": page.has_more,
    }


TOOL = ReadTool(
    name="list_changes",
    description=(
        "A board's timeline entries after since, oldest first, with their task now; text cut"
        " to 280. Pass cursor back while has_more. Dedupe by id."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "board_id": {"type": "integer", "minimum": 1, "description": "From list_boards."},
            "since": {
                "type": "integer",
                "minimum": 0,
                "description": (
                    "Cursor from get_board_version or list_changes; 0 = from the start."
                ),
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_CHANGES_LIMIT,
                "description": f"Entries per call; {DEFAULT_CHANGES_LIMIT} when left out.",
            },
        },
        "required": ["board_id", "since"],
        "additionalProperties": False,
    },
    handler=_list_changes,
)

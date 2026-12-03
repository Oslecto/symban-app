from apps.boards.domain.exceptions import BoardError
from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.ports import domain_errors_as_tool_errors, tag_json
from apps.tasks.usecases import list_tags

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "board_id": {"type": "integer", "minimum": 1, "description": "From list_boards."},
    },
    "required": ["board_id"],
    "additionalProperties": False,
}


def _list_tags(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((BoardError,)):
        tags = list_tags.execute(scope.workspace_id, arguments["board_id"])
    return {"tags": [{**tag_json(tag), "task_count": tag.task_count} for tag in tags]}


TOOL = ReadTool(
    name="list_tags",
    description=(
        "A board's tags in board order: {id, name, color, task_count}; task_count includes "
        "archived tasks."
    ),
    input_schema=INPUT_SCHEMA,
    handler=_list_tags,
)

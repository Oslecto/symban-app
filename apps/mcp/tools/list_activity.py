from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.domain.timeline import entry_json
from apps.tasks.usecases import list_activity

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1},
        "limit": {
            "type": "integer",
            "minimum": 1,
            "description": "How many of the newest entries; 200 when left out, never more.",
        },
    },
    "required": ["task_id"],
    "additionalProperties": False,
}


def _list_activity(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    # The same use case as the task modal's timeline (ADR-001).
    with domain_errors_as_tool_errors((TaskError,)):
        entries = list_activity.execute(
            scope.workspace_id, arguments["task_id"], arguments.get("limit")
        )
    return {"activity": [entry_json(entry) for entry in entries]}


TOOL = ReadTool(
    name="list_activity",
    description=(
        "A task's timeline, oldest first: creation, edits, moves, assignments, agent status,"
        " comments, approval requests and answers."
    ),
    input_schema=INPUT_SCHEMA,
    handler=_list_activity,
)

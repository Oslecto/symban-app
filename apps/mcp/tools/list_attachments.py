from apps.mcp.agent import InWorkspace
from apps.mcp.tools.attachment_json import attachment_json
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import list_attachments

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {"task_id": {"type": "integer", "minimum": 1}},
    "required": ["task_id"],
    "additionalProperties": False,
}


def _list_attachments(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    # The same use case as the task modal's attachments (ADR-001).
    with domain_errors_as_tool_errors((TaskError,)):
        attachments = list_attachments.execute(scope.workspace_id, arguments["task_id"])
    return {"attachments": [attachment_json(attachment) for attachment in attachments]}


TOOL = ReadTool(
    name="list_attachments",
    description=(
        "A task's files, oldest first, without bytes (get_attachment): name, type, size, "
        "sha256, uploader, date and url."
    ),
    input_schema=INPUT_SCHEMA,
    handler=_list_attachments,
)

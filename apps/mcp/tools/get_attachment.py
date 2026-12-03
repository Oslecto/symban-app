import base64

from apps.mcp.agent import InWorkspace
from apps.mcp.tools.attachment_json import (
    ATTACHMENT_ID_PROPERTY,
    attachment_id_argument,
    attachment_json,
)
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.tasks.domain.attachments import MAX_CHUNK_BYTES
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import read_attachment_chunk

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "attachment_id": ATTACHMENT_ID_PROPERTY,
        "offset": {
            "type": "integer",
            "minimum": 0,
            "description": "Where the piece starts, in bytes of the file. 0 when omitted.",
        },
        "length": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_CHUNK_BYTES,
            "description": f"How many bytes at most. {MAX_CHUNK_BYTES} when omitted.",
        },
    },
    "required": ["attachment_id"],
    "additionalProperties": False,
}


def _get_attachment(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    # One path for any size (K169): a client that cannot GET `url` with the
    # token (an OAuth connector never holds it) still reads every file.
    attachment_id = attachment_id_argument(arguments)
    with domain_errors_as_tool_errors((TaskError,)):
        chunk = read_attachment_chunk.execute(
            scope.workspace_id,
            attachment_id,
            offset=arguments.get("offset", 0),
            length=arguments.get("length", MAX_CHUNK_BYTES),
        )
    return {
        "attachment": {
            **attachment_json(chunk.attachment),
            "content_base64": base64.b64encode(chunk.data).decode("ascii"),
            "offset": chunk.offset,
            "length": chunk.length,
            "has_more": chunk.has_more,
            "next_offset": chunk.next_offset,
        }
    }


TOOL = ReadTool(
    name="get_attachment",
    description=(
        "An attachment with its bytes (content_base64), at most 1 MB per call. Larger: call "
        "again with offset = next_offset while has_more, join, check sha256."
    ),
    input_schema=INPUT_SCHEMA,
    handler=_get_attachment,
)

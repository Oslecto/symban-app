import base64
import binascii

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.attachment_json import attachment_json
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, ToolError, WriteTool, with_as_agent
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.tasks.domain.attachments import MCP_MAX_BYTES
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import add_attachment

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1},
        "filename": {
            "type": "string",
            "minLength": 1,
            "description": "The file's name, e.g. build.log; any path is dropped.",
        },
        "content_base64": {
            "type": "string",
            "minLength": 1,
            "description": "Base64, <=5 MB: image, PDF, ZIP, media, html/txt/log/csv/json/md.",
        },
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["task_id", "filename", "content_base64", "event_id"],
    "additionalProperties": False,
}


def _decoded(content_base64: str) -> bytes:
    # The base64 text is ~4/3 of the bytes: refuse an oversized one before
    # decoding it, then the use case checks the exact size.
    if len(content_base64) > (MCP_MAX_BYTES // 3 + 1) * 4:
        raise ToolError(f"File too large (max {MCP_MAX_BYTES // (1024 * 1024)} MB).")
    try:
        return base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ToolError("content_base64 is not valid base64.") from exc


def _add_attachment(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    # The same use case as the task modal's upload (ADR-001, K85.3).
    content = _decoded(arguments["content_base64"])
    with domain_errors_as_tool_errors((TaskError, AgentError)):
        attachment = add_attachment.execute(
            agent.workspace_id,
            arguments["task_id"],
            arguments["filename"],
            content,
            limit=MCP_MAX_BYTES,
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return {"attachment": attachment_json(attachment)}


TOOL = WriteTool(
    name="add_attachment",
    description=(
        "Attach a small file to a task, as you, in base64 (at most 5 MB); url downloads it"
        " with your token. Images and big files: create_upload_link."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_add_attachment,
)

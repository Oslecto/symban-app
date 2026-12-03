"""How the attachment tools (K85) read an attachment id and send an
attachment."""

from uuid import UUID

from apps.mcp.tools.base import JSONObject, ToolError
from apps.tasks.domain.attachments import AttachmentInfo
from apps.tasks.domain.exceptions import AttachmentNotFound

ATTACHMENT_ID_PROPERTY: JSONObject = {
    "type": "string",
    "minLength": 1,
    "description": "The attachment's id, a UUID (list_attachments, get_task).",
}


def attachment_id_argument(arguments: JSONObject) -> UUID:
    """The `attachment_id` argument as a UUID. A malformed one is answered
    as not found, like an id of another workspace."""
    try:
        return UUID(arguments["attachment_id"])
    except ValueError as exc:
        raise ToolError(str(AttachmentNotFound())) from exc


def attachment_json(attachment: AttachmentInfo) -> JSONObject:
    author = attachment.uploaded_by
    return {
        "id": str(attachment.id),
        "task_id": attachment.task_id,
        "filename": attachment.filename,
        "content_type": attachment.content_type,
        "size": attachment.size,
        "sha256": attachment.sha256,
        "uploaded_by": {"kind": author.kind, "id": author.id, "name": author.name},
        "created_at": attachment.created_at.isoformat(),
        # A path on this server: GET it with the same Bearer token (K85.2).
        "url": attachment.path,
        # Write it into a description or comment to show the file (K91).
        "markdown": attachment.markdown,
    }

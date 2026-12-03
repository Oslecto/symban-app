from uuid import UUID

from apps.tasks.domain.attachments import AttachmentChunk, chunk_bounds
from apps.tasks.domain.exceptions import AttachmentNotFound
from apps.tasks.gateways import attachment_gateway, attachment_storage_gateway
from apps.tasks.usecases._attachments import attachment_info
from core.user_action import user_action


@user_action("get_attachment")
def execute(workspace_id: int, attachment_id: UUID, *, offset: int, length: int) -> AttachmentChunk:
    """A piece of an attachment of the caller's workspace (K169): up to
    `length` bytes from `offset`, read from the storage without the rest of
    the file. Read-only, so it takes no actor and is safe to repeat.

    Raises AttachmentNotFound (unknown, removed or another workspace's, so
    ids cannot be probed), AttachmentRangeOutOfBounds, InvalidChunkLength
    or AttachmentsNotConfigured.
    """
    row = attachment_gateway.find(workspace_id, attachment_id)
    if row is None:
        raise AttachmentNotFound()
    info = attachment_info(row)
    size = chunk_bounds(info.size, offset, length)
    # An empty file has nothing to read, and S3 has no empty Range.
    data = attachment_storage_gateway.read_range(row.storage_key, offset, size) if size else b""
    return AttachmentChunk(info, offset, data)

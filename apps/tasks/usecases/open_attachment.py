from dataclasses import dataclass
from typing import IO
from uuid import UUID

from apps.tasks.domain.attachments import AttachmentInfo
from apps.tasks.domain.exceptions import AttachmentNotFound
from apps.tasks.gateways import attachment_gateway, attachment_storage_gateway
from apps.tasks.usecases._attachments import attachment_info
from core.user_action import user_action


@dataclass(frozen=True)
class OpenedAttachment:
    """An attachment and its bytes, open for reading; the caller closes
    `file` (a `with` block does)."""

    attachment: AttachmentInfo
    file: IO[bytes]


@user_action("get_attachment")
def execute(workspace_id: int, attachment_id: UUID) -> OpenedAttachment:
    """One attachment of the caller's workspace with its bytes (K85): what
    the download (K85.2) streams. `get_attachment` reads pieces instead
    (read_attachment_chunk, K169).

    Raises AttachmentNotFound (unknown, removed or another workspace's), or
    AttachmentsNotConfigured.
    """
    row = attachment_gateway.find(workspace_id, attachment_id)
    if row is None:
        raise AttachmentNotFound()
    return OpenedAttachment(
        attachment_info(row), attachment_storage_gateway.open_file(row.storage_key)
    )

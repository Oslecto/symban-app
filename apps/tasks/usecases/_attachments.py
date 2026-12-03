"""Shared by the attachment use cases (K85): a stored row as people and
agents read it."""

from typing import TYPE_CHECKING

from apps.tasks.domain.attachments import AttachmentInfo
from apps.tasks.usecases._timeline import author_of

if TYPE_CHECKING:
    from apps.tasks.models import Attachment


def attachment_info(row: "Attachment") -> AttachmentInfo:
    return AttachmentInfo(
        id=row.pk,
        task_id=row.task_id,
        filename=row.filename,
        content_type=row.content_type,
        size=row.size,
        sha256=row.sha256,
        uploaded_by=author_of(
            row.uploaded_by_kind,
            row.uploaded_by_agent,
            row.uploaded_by_person,
            row.uploaded_by_integration,
        ),
        created_at=row.created_at,
        removed=row.removed_at is not None,
    )

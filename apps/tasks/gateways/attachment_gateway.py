"""Attachment rows (K85): metadata only; the bytes are in the storage
(attachment_storage_gateway)."""

from typing import TYPE_CHECKING
from uuid import UUID

from django.db.models import Count
from django.utils import timezone

from apps.agents.domain.actors import Actor, ActorKind
from apps.tasks.models import Attachment

if TYPE_CHECKING:
    from django.db.models import QuerySet

_UPLOADER_FIELDS = {
    ActorKind.PERSON: "uploaded_by_person_id",
    ActorKind.AGENT: "uploaded_by_agent_id",
    ActorKind.INTEGRATION: "uploaded_by_integration_id",
}
_UPLOADERS = ("uploaded_by_person__membership", "uploaded_by_agent", "uploaded_by_integration")


def create(
    attachment_id: UUID,
    *,
    task_id: int,
    workspace_id: int,
    filename: str,
    content_type: str,
    size: int,
    sha256: str,
    storage_key: str,
    uploaded_by: Actor,
) -> Attachment:
    """Insert the row; the bytes must already be stored under `storage_key`.
    The uploader is filed under its own kind, never as another's id."""
    uploader = {
        "uploaded_by_kind": uploaded_by.kind.value,
        _UPLOADER_FIELDS[uploaded_by.kind]: uploaded_by.id,
    }
    return Attachment.objects.create(
        id=attachment_id,
        task_id=task_id,
        workspace_id=workspace_id,
        filename=filename,
        content_type=content_type,
        size=size,
        sha256=sha256,
        storage_key=storage_key,
        **uploader,
    )


def _active() -> "QuerySet[Attachment]":
    return Attachment.objects.select_related(*_UPLOADERS).filter(removed_at__isnull=True)


def find(workspace_id: int, attachment_id: UUID) -> Attachment | None:
    """The attachment with its uploader loaded, or None when it is not in
    that workspace or was removed."""
    return _active().filter(workspace_id=workspace_id, pk=attachment_id).first()


def count_for_board(board_id: int) -> dict[int, int]:
    """How many attachments, not removed, each task of the board has; tasks
    with none are left out."""
    rows = (
        Attachment.objects.filter(task__board_id=board_id, removed_at__isnull=True)
        .values("task_id")
        .annotate(count=Count("pk"))
    )
    return {row["task_id"]: row["count"] for row in rows}


def count_for_task(task_id: int) -> int:
    return Attachment.objects.filter(task_id=task_id, removed_at__isnull=True).count()


def get(attachment_id: UUID) -> Attachment:
    """The attachment, removed or not, with its uploader loaded: what a
    replayed call answers with."""
    return Attachment.objects.select_related(*_UPLOADERS).get(pk=attachment_id)


def list_for_task(task_id: int) -> list[Attachment]:
    """The task's attachments that were not removed, oldest first."""
    return list(_active().filter(task_id=task_id).order_by("created_at", "pk"))


def lock(workspace_id: int, attachment_id: UUID) -> Attachment | None:
    """The attachment with its task, row-locked until the transaction ends,
    or None when it is not in that workspace or was removed. A concurrent
    removal waits here, then finds it removed (Postgres re-checks the
    condition on the locked row)."""
    return (
        Attachment.objects.select_related("task")
        .select_for_update(of=("self",))
        .filter(workspace_id=workspace_id, pk=attachment_id, removed_at__isnull=True)
        .first()
    )


def mark_removed(attachment_id: UUID) -> None:
    """Remove it logically; call with the row locked (lock)."""
    Attachment.objects.filter(pk=attachment_id).update(removed_at=timezone.now())

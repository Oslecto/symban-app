from uuid import UUID, uuid4

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.attachments import (
    AttachmentInfo,
    check_size,
    detect_content_type,
    normalize_filename,
    sha256_hex,
    storage_key,
)
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.gateways import (
    activity_gateway,
    attachment_gateway,
    attachment_storage_gateway,
    task_gateway,
)
from apps.tasks.usecases._attachments import attachment_info
from apps.tasks.usecases._live import task_changed
from core.user_action import user_action


@user_action("add_attachment")
def execute(
    workspace_id: int,
    task_id: int,
    filename: str,
    content: bytes,
    *,
    limit: int,
    actor: Actor,
    event: AgentEvent | None = None,
) -> AttachmentInfo:
    """Attach a file to a task of the caller's workspace, as `actor` (K85).

    The name is normalized and the type comes from the content
    (domain/attachments.py); `limit` is the adapter's (UI_MAX_BYTES or
    MCP_MAX_BYTES). The bytes go to the attachments storage under a new
    random id, then the row and an "attached" timeline entry, in one
    transaction.

    An attachment cannot be derived from state, so the MCP tool keys it by
    (agent, event_id), claimed first in the same transaction (CLAUDE.md,
    "Idempotency"): a replay answers with the first call's attachment and
    stores nothing. A call that fails rolls the claim back, so the agent can
    retry with the same id. If the row fails after the bytes were stored,
    they stay unreferenced under a key nobody knows, until the purge (K92).

    Raises InvalidAttachmentName, FileTooLarge, FileTypeNotAllowed,
    TaskNotFound (also for another workspace), ActingAgentOnAnotherBoard,
    or AttachmentsNotConfigured. An integration attaches only an email's
    files (K136.2).
    """
    name = normalize_filename(filename)
    check_size(len(content), limit)
    content_type = detect_content_type(name, content)
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "add_attachment"):
            first = UUID(event_gateway.get_result(event)["attachment_id"])
            return attachment_info(attachment_gateway.get(first))
        task = task_gateway.find_task(workspace_id, task_id)
        if task is None:
            raise TaskNotFound()
        check_acting_board.execute(actor, task.column.board_id)
        attachment_id = uuid4()
        stored_key = attachment_storage_gateway.save(
            storage_key(workspace_id, attachment_id), content
        )
        attachment_gateway.create(
            attachment_id,
            task_id=task_id,
            workspace_id=workspace_id,
            filename=name,
            content_type=content_type,
            size=len(content),
            sha256=sha256_hex(content),
            storage_key=stored_key,
            uploaded_by=actor,
        )
        activity_gateway.record(
            task_id,
            ActivityKind.ATTACHED,
            actor,
            payload={"attachment": {"id": str(attachment_id), "name": name}},
        )
        if event is not None:
            event_gateway.save_result(event, {"attachment_id": str(attachment_id)})
        task_changed(task_id)
        return attachment_info(attachment_gateway.get(attachment_id))

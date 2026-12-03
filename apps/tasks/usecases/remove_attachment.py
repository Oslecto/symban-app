from uuid import UUID

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.attachments import AttachmentInfo
from apps.tasks.domain.exceptions import AttachmentNotFound
from apps.tasks.gateways import activity_gateway, attachment_gateway
from apps.tasks.usecases._attachments import attachment_info
from apps.tasks.usecases._live import task_changed
from core.user_action import user_action


@user_action("remove_attachment")
def execute(
    workspace_id: int,
    attachment_id: UUID,
    *,
    actor: Actor,
    event: AgentEvent | None = None,
) -> AttachmentInfo:
    """Remove an attachment of the caller's workspace, as `actor` (K85).

    Logical: the row gets `removed_at` and leaves every list and download;
    the bytes stay until the purge (K92). The row is locked first, so of
    two concurrent calls only one writes the "attachment_removed" entry;
    the other finds it removed. The MCP tool also keys it by (agent, event_id), claimed first in
    the same transaction: a replay answers with the first result, where a
    second removal without it gets AttachmentNotFound.

    Raises AttachmentNotFound (unknown, already removed or another
    workspace's) or ActingAgentOnAnotherBoard.
    """
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "remove_attachment"):
            first = UUID(event_gateway.get_result(event)["attachment_id"])
            return attachment_info(attachment_gateway.get(first))
        row = attachment_gateway.lock(workspace_id, attachment_id)
        if row is None:
            raise AttachmentNotFound()
        check_acting_board.execute(actor, row.task.board_id)
        attachment_gateway.mark_removed(attachment_id)
        activity_gateway.record(
            row.task_id,
            ActivityKind.ATTACHMENT_REMOVED,
            actor,
            payload={"attachment": {"id": str(attachment_id), "name": row.filename}},
        )
        if event is not None:
            event_gateway.save_result(event, {"attachment_id": str(attachment_id)})
        task_changed(row.task_id)
        return attachment_info(attachment_gateway.get(attachment_id))

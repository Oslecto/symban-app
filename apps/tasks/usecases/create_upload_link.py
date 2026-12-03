from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.events import AgentEvent
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.tasks.domain.exceptions import AttachmentsNotConfigured, TaskNotFound
from apps.tasks.domain.upload_links import UPLOAD_LINK_TTL, UploadLink, link_token, token_digest
from apps.tasks.gateways import attachment_storage_gateway, task_gateway, upload_link_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.tasks.models import UploadLink as UploadLinkRow

ACTION = "create_upload_link"


@user_action(ACTION)
def execute(auth: AuthContext, task_id: int, *, actor: Actor, event: AgentEvent) -> UploadLink:
    """A one-use link to attach a file to a task, as `actor` (K434): the
    agent's shell sends the file to it, outside the model, and
    upload_with_link attaches it through add_attachment.

    The MCP layer has already checked that `auth` reaches the task
    (apps/mcp/reach.py); upload_with_link checks it again when the file
    comes. A link cannot be derived from state, so it is keyed by
    (agent, event_id), claimed first in the transaction: a replay answers
    with the same link, whose token is derived again from its id (it is
    never stored), and stores nothing.

    Raises TaskNotFound (also another workspace), ActingAgentOnAnotherBoard,
    BoardArchived, AttachmentsNotConfigured or EventIdUsedByAnotherAction.
    """
    with transaction.atomic():
        if not event_gateway.claim(event, ACTION):
            first = UUID(event_gateway.get_result(event)["upload_link_id"])
            return _issued(upload_link_gateway.get(first))
        task = task_gateway.find_task(auth.workspace_id, task_id)
        if task is None:
            raise TaskNotFound()
        check_acting_board.execute(actor, task.column.board_id)
        if not attachment_storage_gateway.is_configured():
            raise AttachmentsNotConfigured()
        link_id = uuid4()
        row = upload_link_gateway.create(
            link_id,
            token_digest=token_digest(link_token(settings.SECRET_KEY, link_id)),
            task_id=task_id,
            agent_id=actor.id,
            auth=auth,
            expires_at=timezone.now() + UPLOAD_LINK_TTL,
        )
        event_gateway.save_result(event, {"upload_link_id": str(link_id)})
        return _issued(row)


def _issued(row: "UploadLinkRow") -> UploadLink:
    return UploadLink(
        task_id=row.task_id,
        token=link_token(settings.SECRET_KEY, row.pk),
        expires_at=row.expires_at,
    )

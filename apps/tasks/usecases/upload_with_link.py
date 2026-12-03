from django.db import transaction
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.usecases import check_reach, get_workspace_agent
from apps.tasks.domain.attachments import MCP_MAX_BYTES, AttachmentInfo
from apps.tasks.domain.exceptions import (
    UploadLinkError,
    UploadLinkExpired,
    UploadLinkNotFound,
    UploadLinkUsed,
)
from apps.tasks.domain.upload_links import token_digest
from apps.tasks.gateways import upload_link_gateway
from apps.tasks.usecases import add_attachment
from core import request_credential
from core.user_action import user_action


@user_action("create_upload_link")
def execute(token: str, filename: str, content: bytes) -> AttachmentInfo:
    """Attach the file sent to an upload link (K434), through add_attachment:
    the same limit as the MCP tool (MCP_MAX_BYTES), the type from the bytes,
    the `attached` timeline entry, the live update.

    The link is spent by a compare-and-set in the same transaction as the
    attachment, so it makes one file: a second upload, concurrent or not,
    finds it used. A refused file (too large, wrong type, out of reach)
    rolls the spend back, so the agent can send another to the same link.

    The upload is checked as the MCP call that asked for the link would be,
    since the task or the agent may have changed in between: the credential
    must still reach the task and the agent, the agent must not be archived,
    and add_attachment checks the agent's board and that it is not archived.
    The credential is bound around the write, so the timeline entry names
    it as that call would (request_credential).

    Raises UploadLinkNotFound, UploadLinkExpired, UploadLinkUsed,
    TaskNotFound, AgentNotFound, AgentArchived, ActingAgentOnAnotherBoard,
    BoardArchived and add_attachment's errors.
    """
    digest = token_digest(token)
    with transaction.atomic():
        link = upload_link_gateway.spend(digest, timezone.now())
        if link is None:
            raise _why_not_spent(digest)
        auth = upload_link_gateway.credential(link)
        check_reach.task(auth.viewer, link.task_id)
        check_reach.agent(auth.viewer, link.agent_id)
        get_workspace_agent.execute(link.workspace_id, link.agent_id)
        with request_credential.bound(auth):
            attachment = add_attachment.execute(
                link.workspace_id,
                link.task_id,
                filename,
                content,
                limit=MCP_MAX_BYTES,
                actor=Actor.agent(link.agent_id),
            )
        upload_link_gateway.set_attachment(link.pk, attachment.id)
        return attachment


def _why_not_spent(digest: str) -> UploadLinkError:
    link = upload_link_gateway.find(digest)
    if link is None:
        return UploadLinkNotFound()
    if link.used_at is not None:
        return UploadLinkUsed()
    return UploadLinkExpired()

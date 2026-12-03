from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.integrations.domain.deliveries import (
    DeliveryStatus,
    Extracted,
    failure_reason,
)
from apps.integrations.domain.email import DEFAULT_EMAIL, EmailSettings, ReplyMode, sender_allowed
from apps.integrations.domain.email_content import (
    NOT_AUTHENTICATED,
    SENDER_NOT_ALLOWED,
    InboundEmail,
    email_description,
    email_title,
    is_download_url,
    pick_attachments,
    reply_comment,
)
from apps.integrations.domain.entities import GroupedDone
from apps.integrations.domain.exceptions import (
    DeliveryNotFound,
    EmailUnreadable,
    InvalidInboundEmail,
)
from apps.integrations.domain.grouping import DeliveryEffect, decide
from apps.integrations.domain.rules import Action
from apps.integrations.gateways import (
    delivery_gateway,
    group_gateway,
    inbound_email_gateway,
    integration_gateway,
)
from apps.integrations.usecases._grouped import task_state
from apps.integrations.usecases._switched_on import off_reason
from apps.tasks.domain.attachments import MCP_MAX_BYTES, detect_content_type, normalize_filename
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import FileTypeNotAllowed, InvalidAttachmentName
from apps.tasks.usecases import (
    add_attachment,
    add_comment,
    attachments_enabled,
    create_task,
    move_task,
)

if TYPE_CHECKING:
    from apps.integrations.models import Integration
    from apps.tasks.models import Task


@dataclass(frozen=True)
class _File:
    name: str
    content: bytes


@dataclass(frozen=True)
class _Read:
    """The email, the files it keeps and how many it skipped."""

    email: InboundEmail
    files: tuple[_File, ...]
    skipped: int


def execute(delivery_id: int) -> None:
    """Apply an email's delivery (the worker's job, K136.2): read the email
    from Resend, check who sent it, and make its task, or comment on its
    thread's task, as the integration. Nobody is assigned and no agent is
    started (ADR-002, "Email").

    Refused (Delivery `rejected`, nothing made): the From's domain did not
    vouch for it (is_authenticated: DKIM or DMARC pass), or the From read
    from Resend is not an allowed sender. The endpoint only saw the
    webhook's From, which anyone can write.

    A reply (In-Reply-To, References) to a message of a task comments on
    it, or reopens it when done (on_grouped_done), unless `replies` is
    `new`. Every applied message points its own Message-ID at its task, so
    the thread's next reply finds it. With `keep_attachments`, the email's
    files (MAX_ATTACHMENTS of up to MCP_MAX_BYTES, of a type tasks accept)
    become the task's, uploaded by the integration; the rest is named.

    Idempotent (CLAUDE.md, "Idempotency"): a delivery is read only while
    pending; it is applied under the integration's row lock with a
    compare-and-set in the same transaction as the effect, so a second run
    finds it taken. Resend unreachable (transient) fails it keeping the
    email id, and raises: running the job again reads it again. Any other
    Resend refusal fails it for good. Nothing of the email is logged.

    Raises DeliveryNotFound when the delivery is gone (swept).
    """
    delivery = delivery_gateway.find(delivery_id)
    if delivery is None:
        raise DeliveryNotFound()
    if not delivery_gateway.is_pending_email(delivery_id):
        return
    settings = integration_gateway.email_of(delivery.integration) or DEFAULT_EMAIL
    try:
        read = _read(delivery_id, Extracted.from_json(delivery.extracted).email_id, settings)
    except EmailUnreadable as failure:
        if not failure.transient:
            _fail(delivery_id, failure)
            return
        delivery_gateway.fail_retryable(delivery_id, failure_reason(failure))
        raise
    except InvalidInboundEmail as failure:
        _fail(delivery_id, failure)
        return
    if read is None:
        return
    with transaction.atomic():
        integration = integration_gateway.lock_for_delivery(delivery.integration_id)
        if not delivery_gateway.claim_email(delivery_id):
            return
        off = off_reason(integration)
        if off is not None:
            # Turned off (or its board archived) between the webhook and the
            # worker: off means no new task (set_integration_enabled).
            _finish(delivery_id, DeliveryStatus.FAILED, None, None, off)
            return
        effect, task_id = _apply(integration, read, settings.replies)
        _finish(delivery_id, DeliveryStatus.APPLIED, effect, task_id, "")


def _read(delivery_id: int, email_id: str, settings: EmailSettings) -> _Read | None:
    """The email and its files, or None when its sender is refused (the
    delivery is then rejected): checked before any file is downloaded."""
    email = inbound_email_gateway.get_email(email_id)
    if not email.authenticated:
        delivery_gateway.reject_pending(delivery_id, NOT_AUTHENTICATED)
        return None
    if not sender_allowed(email.sender, settings):
        delivery_gateway.reject_pending(delivery_id, SENDER_NOT_ALLOWED)
        return None
    if not settings.keep_attachments:
        return _Read(email, (), 0)
    return _Read(email, *_files(email_id, email))


def _files(email_id: str, email: InboundEmail) -> tuple[tuple[_File, ...], int]:
    wanted, skipped = pick_attachments(email.attachments, max_bytes=MCP_MAX_BYTES)
    if not wanted:
        return (), skipped
    if not attachments_enabled.execute():
        return (), skipped + len(wanted)
    links = {
        link.id: link.download_url for link in inbound_email_gateway.list_attachment_links(email_id)
    }
    downloaded = (_download(links.get(a.id, ""), a.filename) for a in wanted)
    files = tuple(file for file in downloaded if file is not None)
    return files, skipped + len(wanted) - len(files)


def _download(url: str, filename: str) -> _File | None:
    """The file, or None when it cannot be kept: a link off Resend, an
    expired one, larger than it said, or of a type tasks refuse. Resend
    unreachable raises (transient)."""
    if not is_download_url(url):
        return None
    try:
        content = inbound_email_gateway.download(url, max_bytes=MCP_MAX_BYTES)
    except EmailUnreadable as failure:
        if failure.transient:
            raise
        return None
    if content is None:
        return None
    try:
        name = normalize_filename(filename)
        detect_content_type(name, content)
    except (FileTypeNotAllowed, InvalidAttachmentName):
        return None
    return _File(name, content)


def _apply(
    integration: "Integration", read: _Read, replies: ReplyMode
) -> tuple[DeliveryEffect, int]:
    """Create the task, or comment on (or reopen) the thread's; then its
    files, and this message's own key pointed at it."""
    email = read.email
    actor = Actor.integration(integration.pk)
    workspace_id = integration.board.workspace_id
    task = _thread_task(integration.pk, email.thread_keys) if replies is ReplyMode.COMMENT else None
    state = task_state(integration, task)
    # An email is a create: never ignored, at worst a new task.
    effect = (
        decide(Action.CREATE, state, GroupedDone(integration.on_grouped_done)).effect
        or DeliveryEffect.CREATED
    )
    if task is None or effect is DeliveryEffect.CREATED:
        effect = DeliveryEffect.CREATED
        description = email_description(email.sender, email.text, read.skipped)
        task_id = create_task.execute(
            workspace_id,
            integration.column_id,
            TaskData(email_title(email.subject), description),
            actor=actor,
        ).pk
    else:
        task_id = task.pk
        if effect is DeliveryEffect.REOPENED:
            move_task.execute(workspace_id, task_id, integration.column_id, actor=actor)
        comment = reply_comment(email.sender, email.reply_text, read.skipped)
        add_comment.execute(workspace_id, task_id, comment, actor=actor)
    for file in read.files:
        add_attachment.execute(
            workspace_id, task_id, file.name, file.content, limit=MCP_MAX_BYTES, actor=actor
        )
    if email.message_key:
        group_gateway.point_group(integration.pk, email.message_key, task_id)
    return effect, task_id


def _thread_task(integration_id: int, keys: tuple[str, ...]) -> "Task | None":
    """The task of the nearest message this one answers, if any."""
    for key in keys:
        task = group_gateway.find_task(integration_id, key)
        if task is not None:
            return task
    return None


def _fail(delivery_id: int, failure: Exception) -> None:
    """Resend refused (or sent what it does not document): failed for good,
    the email id dropped."""
    _finish(delivery_id, DeliveryStatus.FAILED, None, None, failure_reason(failure))


def _finish(
    delivery_id: int,
    status: DeliveryStatus,
    effect: DeliveryEffect | None,
    task_id: int | None,
    reason: str,
) -> None:
    delivery_gateway.finish(
        delivery_id, status=status, effect=effect, task_id=task_id, reason=reason
    )

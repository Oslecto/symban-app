"""The worker's half of a lifecycle email (K322): check it is still due,
take one attempt, send it, record what happened. At most one email per
row, whatever the replays (CLAUDE.md, "Idempotency")."""

from django.conf import settings
from django.utils.timezone import now

from apps.accounts.domain.exceptions import EmailNotConfigured, EmailRejected
from apps.accounts.gateways import email_gateway
from apps.lifecycle.domain.emails import (
    DueEmail,
    EmailKind,
    EmailStatus,
    has_placeholder,
    idempotency_key,
)
from apps.lifecycle.domain.exceptions import PlaceholderInEmail
from apps.lifecycle.domain.timing import MAX_ATTEMPTS, RETRY_AFTER
from apps.lifecycle.gateways import lifecycle_email_gateway, message_gateway, unsubscribe_gateway
from apps.lifecycle.usecases import due_emails


def execute(email_id: int) -> bool:
    """Send the email of this row. True when this run sent it. False while
    the emails are off (the row waits, pending), when the row is no longer
    pending (a replay), when another run holds the attempt, or when it is no
    longer due (the row becomes skipped: the person connected an agent,
    wrote on a card or opted out since the sweep).

    Raises LifecycleEmailNotFound; EmailNotConfigured and PlaceholderInEmail
    before taking an attempt; and whatever fails after it (EmailNotSent,
    EmailRejected...), recorded on the row first: still pending while
    attempts are left and the failure is worth retrying, failed otherwise.
    The row is never marked sent without Resend's acceptance.
    """
    email = lifecycle_email_gateway.get(email_id)
    if not settings.LIFECYCLE_EMAILS_ENABLED or email.status != EmailStatus.PENDING:
        return False
    if not email_gateway.is_configured():
        raise EmailNotConfigured()
    kind = EmailKind(email.kind)
    if not _still_due(email.person_id, email.workspace_id, kind):
        lifecycle_email_gateway.mark_skipped(email.pk)
        return False
    unsubscribe = message_gateway.unsubscribe_link(unsubscribe_gateway.token_for(email.person_id))
    message = message_gateway.lifecycle_email(kind, email.person.email, unsubscribe)
    if has_placeholder(message.subject, message.text, message.html):
        raise PlaceholderInEmail(kind)
    moment = now()
    claimed = lifecycle_email_gateway.claim(
        email.pk,
        attempts=email.attempts,
        now=moment,
        stale_before=moment - RETRY_AFTER,
        max_attempts=MAX_ATTEMPTS,
    )
    if not claimed:
        return False
    try:
        # Resend dedupes by this key: an attempt whose answer was lost is
        # still one email when the next attempt sends it again.
        email_gateway.send(
            message,
            idempotency_key=idempotency_key(kind, email.person_id),
            headers=message_gateway.unsubscribe_headers(unsubscribe),
        )
    except Exception as exc:
        final = isinstance(exc, EmailRejected) or email.attempts + 1 >= MAX_ATTEMPTS
        lifecycle_email_gateway.record_failure(email.pk, type(exc).__name__, final=final)
        raise
    lifecycle_email_gateway.mark_sent(email.pk, now())
    return True


def _still_due(person_id: int, workspace_id: int, kind: EmailKind) -> bool:
    return DueEmail(person_id, workspace_id, kind) in due_emails.execute(person_id=person_id)

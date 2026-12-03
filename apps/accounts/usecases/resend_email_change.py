"""Send the pending email change's link again, and retire the previous one
(K156.3)."""

from django.db import transaction
from django.utils.timezone import now
from django.views.decorators.debug import sensitive_variables

from apps.accounts.domain.exceptions import (
    EmailNotConfigured,
    EmailNotSent,
    EmailRejected,
    NoPendingEmailChange,
)
from apps.accounts.gateways import confirmation_quota_gateway, email_change_gateway, email_gateway
from apps.accounts.usecases._confirmation import issue_token, send_confirmation
from core.user_action import user_action

_SEND_FAILURES = (EmailNotConfigured, EmailNotSent, EmailRejected)


@user_action(ui_only=True)
@sensitive_variables()
def execute(user_id: int) -> str:
    """A new token. The previous link stops working only after this send
    succeeds; a send that fails leaves the old link. Raises
    NoPendingEmailChange, ConfirmationQuotaExceeded, EmailNotConfigured,
    EmailNotSent or EmailRejected. A refusal leaves the current link.

    UI-only (ADR-001, "Account email").
    """
    if not email_gateway.is_configured():
        raise EmailNotConfigured()
    waiting = email_change_gateway.pending_email(user_id)
    if waiting is None:
        raise NoPendingEmailChange()
    # Before rotating, so a refusal does not retire the link already mailed.
    confirmation_quota_gateway.reserve(user_id, waiting)
    raw, digest = issue_token()
    with transaction.atomic():
        email_change_gateway.lock_user(user_id)
        rotated = email_change_gateway.replace_token(user_id, digest, now())
        if rotated is None:
            raise NoPendingEmailChange()
        pending_id, new_email, previous_hash, previous_expiry = rotated
    try:
        send_confirmation(new_email, raw, pending_id, digest)
    except _SEND_FAILURES:
        email_change_gateway.restore_token(pending_id, previous_hash, previous_expiry)
        raise
    return new_email

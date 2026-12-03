"""Ask to sign in with a new email (K156.3). The link goes to that address
only. The login email does not change here."""

from django.db import transaction
from django.utils.timezone import now
from django.views.decorators.debug import sensitive_variables

from apps.accounts.domain.email_change import (
    EmailChangePending,
    normalize_login_email,
    same_login_email,
    screen_current_password,
)
from apps.accounts.domain.exceptions import (
    ConfirmationQuotaExceeded,
    CurrentPasswordIncorrect,
    EmailAddressUnavailable,
    EmailNotConfigured,
    EmailNotSent,
    EmailRejected,
    EmailUnchanged,
    PasswordAttemptsExceeded,
)
from apps.accounts.gateways import (
    confirmation_quota_gateway,
    email_change_gateway,
    email_gateway,
    password_attempt_gateway,
)
from apps.accounts.usecases._confirmation import issue_token, send_confirmation
from core.user_action import user_action

_SEND_FAILURES = (ConfirmationQuotaExceeded, EmailNotConfigured, EmailNotSent, EmailRejected)


# UI-only (ADR-001, "Account email"): request.user only. An agent must not
# change a person's sign-in email or send to it.
@user_action(ui_only=True)
@sensitive_variables()
def execute(user_id: int, new_email: str, password: str) -> EmailChangePending:
    """One pending change. A second request leaves the one already waiting
    and sends nothing. Raises InvalidLoginEmail, EmailUnchanged,
    BlankCurrentPassword, PasswordAttemptsExceeded, CurrentPasswordIncorrect,
    EmailNotConfigured, EmailNotSent, EmailRejected, ConfirmationQuotaExceeded
    or EmailAddressUnavailable.
    """
    normalized = normalize_login_email(new_email)
    _require_current_password(user_id, normalized, password)
    if not email_gateway.is_configured():
        raise EmailNotConfigured()
    return _store_and_send(user_id, normalized)


def _require_current_password(user_id: int, normalized: str, password: str) -> None:
    if same_login_email(email_change_gateway.current_email(user_id), normalized):
        raise EmailUnchanged()
    screen_current_password(password)
    supplied = password
    if password_attempt_gateway.blocked(user_id):
        raise PasswordAttemptsExceeded()
    if not email_change_gateway.password_matches(user_id, supplied):
        password_attempt_gateway.record_failure(user_id)
        raise CurrentPasswordIncorrect()
    password_attempt_gateway.clear(user_id)


def _store_and_send(user_id: int, normalized: str) -> EmailChangePending:
    raw = ""
    digest = ""
    pending_id = 0
    with transaction.atomic():
        email_change_gateway.lock_user(user_id)
        email_change_gateway.lock_address(normalized)
        if same_login_email(email_change_gateway.current_email(user_id), normalized):
            raise EmailUnchanged()
        waiting = email_change_gateway.pending_email(user_id)
        if waiting is not None:
            return EmailChangePending(email=waiting, sent=False)
        if email_change_gateway.taken(user_id, normalized):
            raise EmailAddressUnavailable()
        raw, digest = issue_token()
        pending_id = email_change_gateway.create_pending(user_id, normalized, digest, now())
    try:
        # After the row exists, so a second request that only redisplays a
        # pending change does not spend the quota.
        confirmation_quota_gateway.reserve(user_id, normalized)
        send_confirmation(normalized, raw, pending_id, digest)
    except _SEND_FAILURES:
        email_change_gateway.delete_pending(user_id)
        raise
    return EmailChangePending(email=normalized, sent=True)

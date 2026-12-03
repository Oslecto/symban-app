"""Open a confirmation link and make that address the sign-in email (K156.3)."""

import logging

from django.db import transaction
from django.utils.timezone import now
from django.views.decorators.debug import sensitive_variables

from apps.accounts.domain.email_change import hash_token, notice_idempotency_key
from apps.accounts.domain.exceptions import (
    ConfirmLinkUnusable,
    EmailNotConfigured,
    EmailNotSent,
    EmailRejected,
)
from apps.accounts.gateways import email_change_gateway, email_gateway
from core.user_action import user_action

logger = logging.getLogger(__name__)


@user_action(ui_only=True)
@sensitive_variables()
def execute(token: str) -> str:
    """The new login email. The link works without a session. A wrong,
    expired, used, cancelled or superseded token, and an address that was
    taken in the meantime, all raise ConfirmLinkUnusable. The previous
    address gets a short notice; if that send fails the change still stands.

    UI-only (ADR-001, "Account email").
    """
    raw = token
    digest = hash_token(raw)
    # Set before the transaction so a taken address is deleted and committed
    # before we refuse: raising inside the atomic would put the row back.
    unavailable = False
    previous = ""
    new_email = ""
    pending_id = 0
    with transaction.atomic():
        row = email_change_gateway.lock_pending(digest, now())
        if row is None:
            raise ConfirmLinkUnusable()
        email_change_gateway.lock_address(row.new_email)
        email_change_gateway.lock_user(row.user_id)
        if email_change_gateway.taken(row.user_id, row.new_email):
            email_change_gateway.consume(row.pk)
            unavailable = True
        else:
            previous = email_change_gateway.set_login_email(row.user_id, row.new_email)
            new_email = row.new_email
            pending_id = int(row.pk)
            email_change_gateway.consume(row.pk)
    if unavailable:
        raise ConfirmLinkUnusable()
    _notify_previous_address(previous, new_email, pending_id)
    return new_email


def _notify_previous_address(previous: str, new_email: str, pending_id: int) -> None:
    if not previous or previous.strip().lower() == new_email:
        return
    try:
        message = email_gateway.email_change_notice(previous, new_email)
        email_gateway.send(message, idempotency_key=notice_idempotency_key(pending_id))
    except (EmailNotConfigured, EmailNotSent, EmailRejected) as exc:
        logger.warning(
            "Sign-in email changed but the notice was not sent (%s).", type(exc).__name__
        )

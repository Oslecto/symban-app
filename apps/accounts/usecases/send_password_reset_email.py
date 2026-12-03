"""The worker's half of a password reset (K117): decide whether the
request gets an email, make the token, send it, at most once."""

from django.db import transaction
from django.utils.timezone import now

from apps.accounts.domain.exceptions import EmailNotConfigured
from apps.accounts.domain.reset import eligible_user, idempotency_key, may_send
from apps.accounts.gateways import email_gateway, password_reset_gateway


def execute(reset_email_id: int) -> bool:
    """Send the reset email this row asked for. True when this run sent it.
    False when no account may get it (none, inactive, no usable password,
    email shared), when the account got one in the last five minutes, or
    when another run already sent it (a replay).

    Raises PasswordResetEmailNotFound; EmailNotConfigured before claiming
    anything; and whatever fails after the claim (EmailNotSent,
    EmailRejected, a template error) after undoing it, so reprocessing the
    job sends the email.
    """
    reset = password_reset_gateway.get(reset_email_id)
    if not email_gateway.is_configured():
        raise EmailNotConfigured()
    with transaction.atomic():
        # Locks the account: a second job for it waits here, then sees this
        # one's claim through last_sent_at.
        user_id = eligible_user(password_reset_gateway.candidates_for_update(reset.email))
        if user_id is None:
            return False
        if not may_send(password_reset_gateway.last_sent_at(user_id), now()):
            return False
        if not password_reset_gateway.claim(reset.pk, user_id):
            return False
    # The claim is committed before the relay is called: a run that dies
    # after sending cannot be replayed into a second email.
    try:
        user = password_reset_gateway.user(user_id)
        email = email_gateway.password_reset_email(
            user.email, password_reset_gateway.link_for(user)
        )
        # Resend dedupes by this key: a send whose answer was lost and
        # that is reprocessed (a new claim, a new token) is still one email.
        email_gateway.send(email, idempotency_key=idempotency_key(reset.pk))
    except Exception:
        password_reset_gateway.release(reset.pk)
        raise
    return True

"""The worker's half of a sign-up (K166.1): send the email of one request,
at most once."""

from django.db import transaction
from django.utils.timezone import now

from apps.accounts.domain.exceptions import EmailNotConfigured
from apps.accounts.gateways import email_gateway
from apps.workspaces.domain.signup import SIGNUP_LINK_LIFETIME, idempotency_key, is_usable
from apps.workspaces.gateways import person_gateway, signup_gateway


def execute(pending_id: int) -> bool:
    """Send the email this sign-up asked for: the link, or, when the address
    already has an account, an email saying so (sign in or reset the
    password) with no link. True when this run sent it. False when its link
    expired or was used, or another run already claimed it (a replay).

    Raises PendingSignupNotFound; EmailNotConfigured before claiming
    anything; and whatever fails after the claim (EmailNotSent,
    EmailRejected, a template error) after undoing it, so reprocessing the
    job sends it. The link is the same on every try and so is the key, so
    Resend dedupes a retry whose first answer was lost. If the process dies
    between the claim and the send, that email is lost: the person asks
    again.
    """
    pending = signup_gateway.get(pending_id)
    at = now()
    if pending.sent_at is not None or not is_usable(pending.expires_at, pending.used_at, at):
        return False
    if not email_gateway.is_configured():
        raise EmailNotConfigured()
    # Committed before the relay is called: a run that dies after sending
    # cannot be replayed into a second email.
    with transaction.atomic():
        if not signup_gateway.claim(pending.pk, at):
            return False
    try:
        if person_gateway.account_exists(pending.email):
            email = email_gateway.signup_account_exists_email(pending.email)
        else:
            email = email_gateway.signup_email(
                pending.email, signup_gateway.link_for(pending), SIGNUP_LINK_LIFETIME
            )
        email_gateway.send(email, idempotency_key=idempotency_key(pending.pk))
    except Exception:
        signup_gateway.release(pending.pk)
        raise
    return True

"""When public sign-up is open (K166.1): one decision for the page switch
and every sign-up use case."""

from apps.accounts.gateways import email_gateway
from apps.workspaces.domain.exceptions import SignupClosed
from apps.workspaces.gateways import signup_gateway
from core import spam_check


def is_open() -> bool:
    """SIGNUP_ENABLED is on, this deployment can send email, and it has the
    Turnstile keys (the request fails closed without them)."""
    return signup_gateway.enabled() and email_gateway.is_configured() and spam_check.ready()


def ensure_open() -> None:
    """Raises SignupClosed unless sign-up is open."""
    if not is_open():
        raise SignupClosed()

"""Opting out of the lifecycle emails by the link in one (K322.3)."""

from apps.lifecycle.gateways import unsubscribe_gateway
from core.user_action import user_action


# UI-only: ADR-001 Exceptions, "Unsubscribe link (K322)" (approval #303).
@user_action(ui_only=True)
def execute(token: str) -> None:
    """Opt the person the token names out of every activation and
    reactivation email; their transactional emails are not affected.
    Idempotent. Raises InvalidUnsubscribeToken."""
    unsubscribe_gateway.opt_out(unsubscribe_gateway.person_of(token))

"""Whether the signed-in person has a sign-in email change waiting (K156.3)."""

from apps.accounts.gateways import email_change_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(user_id: int) -> str | None:
    """The address the confirmation was sent to, or None.

    UI-only (ADR-001, "Account email"): an agent must not read it.
    """
    return email_change_gateway.pending_email(user_id)

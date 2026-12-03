"""Whether owners can invite people by email here (K141.2)."""

from apps.accounts.gateways import email_gateway
from apps.workspaces.gateways import invitation_gateway
from core.user_action import user_action


# UI-only (ADR-001, "Workspace people"): it only decides what the Members
# page shows.
@user_action(ui_only=True)
def execute() -> bool:
    """True when invitations are switched on (INVITATIONS_ENABLED, off
    until K143) and this deployment can send email. Otherwise the Members
    page shows no invite form or pending list, and the invite URLs 404."""
    return invitation_gateway.enabled() and email_gateway.is_configured()

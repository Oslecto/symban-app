"""Whether people can reset a forgotten password here (K117)."""

from apps.accounts.gateways import email_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute() -> bool:
    """True when this deployment can send the reset email: the login page
    shows "Forgot password?" and the reset pages answer. Otherwise the link
    is hidden and the pages are 404 (approval #45, decision 11)."""
    return email_gateway.is_configured()

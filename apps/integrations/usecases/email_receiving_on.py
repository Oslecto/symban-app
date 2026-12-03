from apps.integrations.gateways import inbound_email_gateway
from core.user_action import user_action


@user_action("list_integrations")
def execute() -> bool:
    """Whether this deployment receives email to a board (K136): an email
    integration's page warns when it does not, and so does its `email`
    in list_integrations (`receiving`). Never anything about Resend's
    quota (approval #55)."""
    return inbound_email_gateway.is_configured()

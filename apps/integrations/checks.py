"""System checks of the integrations app, registered in apps.py."""

from typing import Any

from django.core.checks import CheckMessage, Info

from apps.integrations.gateways import inbound_email_gateway


def email_receiving_enabled(app_configs: Any, **kwargs: Any) -> list[CheckMessage]:
    """`check --deploy`: say when email to a board (K136) is off.

    Info, not Warning, as accounts.I001: CI runs `check --deploy
    --fail-level WARNING` with production settings and no Resend variables,
    and a deploy without them is valid (only the email preset takes
    nothing).

    Any: Django's check signature (app configs or None, plus keyword
    options it may grow).
    """
    if inbound_email_gateway.is_configured():
        return []
    return [
        Info(
            "Email to a board is off: this deployment receives no email.",
            hint=(
                "Set RESEND_INBOUND_API_KEY (a Resend API key with Full access) and "
                "RESEND_INBOUND_WEBHOOK_SECRET (the whsec_ secret of the email.received "
                "webhook) on the web and the worker service."
            ),
            id="integrations.I001",
        )
    ]

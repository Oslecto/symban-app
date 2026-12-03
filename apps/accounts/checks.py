"""System checks of the accounts app, registered in apps.py."""

from typing import Any

from django.core.checks import CheckMessage, Info

from apps.accounts.gateways import email_gateway


def email_enabled(app_configs: Any, **kwargs: Any) -> list[CheckMessage]:
    """`check --deploy`: say when email, and so password reset (K117), is off.

    Info, not Warning, as tasks.I001 and oauth.I001: CI runs `check --deploy
    --fail-level WARNING` with production settings and no email variables,
    and a deploy without them is valid (people sign in as before; only
    "Forgot password?" is off).

    Any: Django's check signature (app configs or None, plus keyword
    options it may grow).
    """
    if email_gateway.is_configured():
        return []
    return [
        Info(
            "Password reset is off: this deployment cannot send email.",
            hint=(
                "Set EMAIL_HOST_PASSWORD (the Resend API key) and DEFAULT_FROM_EMAIL "
                "on the web and the worker service, and PUBLIC_BASE_URL (or let "
                "Railway inject RAILWAY_PUBLIC_DOMAIN) for the links."
            ),
            id="accounts.I001",
        )
    ]

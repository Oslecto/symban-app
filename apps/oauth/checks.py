"""System checks of the oauth app, registered in apps.py."""

from typing import Any

from django.conf import settings
from django.core.checks import CheckMessage, Info


def oauth_enabled(app_configs: Any, **kwargs: Any) -> list[CheckMessage]:
    """`check --deploy`: say when OAuth for /mcp (K107) is off.

    Info, not Warning, as tasks.I001: CI runs `check --deploy --fail-level
    WARNING` with production settings and neither PUBLIC_BASE_URL nor
    RAILWAY_PUBLIC_DOMAIN, and a deploy without them is valid (MCP tokens
    keep working; only signing in with OAuth is off).

    Any: Django's check signature (app configs or None, plus keyword
    options it may grow).
    """
    if settings.PUBLIC_BASE_URL:
        return []
    return [
        Info(
            "OAuth for MCP is off: there is no public base URL.",
            hint=(
                "Set PUBLIC_BASE_URL (e.g. https://kanban.example.com) on the web "
                "service, or let Railway inject RAILWAY_PUBLIC_DOMAIN."
            ),
            id="oauth.I001",
        )
    ]

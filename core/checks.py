"""System checks of core, registered in apps.py."""

from typing import Any

from django.conf import settings
from django.core.checks import CheckMessage, Info


def error_reporting_enabled(app_configs: Any, **kwargs: Any) -> list[CheckMessage]:
    """`check --deploy`: say when error reporting to Sentry (K128) is off.

    Info, not Warning, as accounts.I001: CI runs `check --deploy --fail-level
    WARNING` with production settings and no SENTRY_DSN, and a deploy without
    it is valid (errors still reach the Railway logs, just not Sentry).

    Any: Django's check signature (app configs or None, plus keyword
    options it may grow).
    """
    if settings.SENTRY_DSN:
        return []
    return [
        Info(
            "Error reporting is off: SENTRY_DSN is not set.",
            hint="Set SENTRY_DSN on the web and the worker service.",
            id="observability.I001",
        )
    ]

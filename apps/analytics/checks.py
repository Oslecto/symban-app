"""System checks of the analytics app, registered in apps.py."""

from typing import Any

from django.core.checks import CheckMessage, Info

from apps.analytics.gateways import amplitude_gateway


def analytics_enabled(app_configs: Any, **kwargs: Any) -> list[CheckMessage]:
    """`check --deploy`: say when analytics is off (K206).

    Info, not Warning, as accounts.I001: CI runs `check --deploy
    --fail-level WARNING` with production settings and no key, and a deploy
    without it is valid (no event is recorded nor sent).

    Any: Django's check signature (app configs or None, plus keyword
    options it may grow).
    """
    if amplitude_gateway.is_configured():
        return []
    return [
        Info(
            "Analytics is off: no event is recorded nor sent to Amplitude.",
            hint="Set AMPLITUDE_API_KEY on the web and the worker service.",
            id="analytics.I001",
        )
    ]

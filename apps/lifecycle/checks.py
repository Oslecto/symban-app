"""System checks of the lifecycle app, registered in apps.py."""

from typing import Any

from django.conf import settings
from django.core.checks import CheckMessage, Warning

from apps.lifecycle.domain.onboarding import is_events_url


def onboarding_events_configured(app_configs: Any, **kwargs: Any) -> list[CheckMessage]:
    """`check --deploy`: the onboarding emitter (K326.5) needs both its URL
    and its secret, and the URL must be https. Neither set is a valid
    deploy (nothing is recorded), so it says nothing.

    Any: Django's check signature (app configs or None, plus keyword
    options it may grow).
    """
    url, secret = settings.ONBOARDING_EVENTS_URL, settings.ONBOARDING_EVENTS_SECRET
    if not url and not secret:
        return []
    if not (url and secret):
        return [
            Warning(
                "Onboarding events are off: only one of ONBOARDING_EVENTS_URL and "
                "ONBOARDING_EVENTS_SECRET is set.",
                hint="Set both on the web and the worker service, or neither.",
                id="lifecycle.W001",
            )
        ]
    if not is_events_url(url):
        return [
            Warning(
                "ONBOARDING_EVENTS_URL must be https (http only to localhost).",
                hint="Use the integration's public URL, https://<host>/hooks/<public_id>/.",
                id="lifecycle.W002",
            )
        ]
    return []

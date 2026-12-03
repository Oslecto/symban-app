"""Amplitude's HTTP API v2 (K206): one POST per event, from the worker.

Standard library only: one POST with a timeout needs no client dependency
(CLAUDE.md, "Dependencies"; same as apps/accounts/gateways/resend_backend).
Amplitude's SDK was ruled out: its own queue and threads fight the worker
and the outbox's idempotency.

Errors keep the HTTP status and nothing else: the body we sent carries the
API key, and the urllib error (not chained) keeps the response.

US endpoint, the default for a new project. A project in the EU region
answers 401 here (`amplitude_check` shows it): the constant then moves to
https://api.eu.amplitude.com/2/httpapi.
"""

import json
import urllib.error
import urllib.request
from http.client import HTTPException

from django.conf import settings

from apps.analytics.domain.exceptions import AnalyticsRejected, AnalyticsUnavailable

API_URL = "https://api2.amplitude.com/2/httpapi"
# A job slot waits on it, not a request; short, so a hanging API fails the
# job instead of holding the slot.
TIMEOUT_SECONDS: float = 5
USER_AGENT = "Symban/1.0 (+https://symban.app)"
# Invalid body or event (400) and body too large (413): a resend is refused
# again. Anything else that is not a 200 (429, 5xx) is worth a later try.
_REFUSED = frozenset({400, 413})


def is_configured() -> bool:
    return bool(settings.AMPLITUDE_API_KEY)


def send(event: dict[str, object]) -> None:
    """POST one event (domain.events.amplitude_event). Returns when Amplitude
    took it (200). Raises AnalyticsRejected (400, 413) or AnalyticsUnavailable
    (unreachable, timeout, any other status)."""
    body = json.dumps(
        {
            "api_key": settings.AMPLITUDE_API_KEY,
            "events": [event],
            # Our ids are short integers; Amplitude refuses ids under 5
            # characters without it.
            "options": {"min_id_length": 1},
        }
    ).encode()
    request = urllib.request.Request(
        API_URL,
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            status: int = response.status
    except urllib.error.HTTPError as exc:
        status = exc.code
    except (OSError, HTTPException):
        raise AnalyticsUnavailable(None) from None
    if status == 200:
        return
    if status in _REFUSED:
        raise AnalyticsRejected(status)
    raise AnalyticsUnavailable(status)

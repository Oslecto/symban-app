"""The POST of one onboarding event (K326.5) to the integration's public
URL, from the worker.

Standard library only, as amplitude_gateway: one POST with a timeout needs
no client dependency. Nothing of the body (it carries an email) nor of the
response is kept or logged: only the status.
"""

import urllib.error
import urllib.request
from http.client import HTTPException

from django.conf import settings

from apps.lifecycle.domain.exceptions import EventsUnanswered
from apps.lifecycle.domain.onboarding import (
    REQUEST_ID_HEADER,
    SIGNATURE_HEADER,
    OnboardingPayload,
    signature,
)

# A job slot waits on it, not a request.
TIMEOUT_SECONDS: float = 5
USER_AGENT = "Symban/1.0 (+https://symban.app)"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is answered, not followed: urllib would repeat the POST
    as a GET without its body, and the URL that redirects (a missing
    trailing slash, a moved domain) is the operator's to fix. The 3xx
    then comes back as an HTTPError, a configuration failure."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def post(payload: OnboardingPayload) -> int:
    """POST the event, signed with ONBOARDING_EVENTS_SECRET, to
    ONBOARDING_EVENTS_URL. Returns the answer's status. Raises
    EventsUnanswered (timeout, network)."""
    body = payload.body()
    request = urllib.request.Request(
        settings.ONBOARDING_EVENTS_URL,
        data=body,
        headers={
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            SIGNATURE_HEADER: signature(settings.ONBOARDING_EVENTS_SECRET, body),
            REQUEST_ID_HEADER: payload.request_id(),
        },
        method="POST",
    )
    try:
        with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
            status: int = response.status
    except urllib.error.HTTPError as exc:
        status = exc.code
    except TimeoutError:
        raise EventsUnanswered(timed_out=True) from None
    except urllib.error.URLError as exc:
        raise EventsUnanswered(timed_out=isinstance(exc.reason, TimeoutError)) from None
    except (OSError, HTTPException):
        raise EventsUnanswered(timed_out=False) from None
    return status

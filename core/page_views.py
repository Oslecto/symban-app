"""`landing_viewed` on the public pages (K207): an explicit decorator, not
middleware (CLAUDE.md, "Modeling"), so a public page is tracked only where
it says so. The decision and the event are the use case's
(apps/analytics/usecases/record_page_view.py); this adapter reads the
request and keeps the device id in a first-party cookie.

The cookie is what lets K208 tie a visit to the account made later
(`signup_completed` sends the same device_id). HttpOnly: no script reads
it. Set only when the view counts, so a signed-in person, an opt-out
(Sec-GPC, DNT), a bot or a prefetch never gets one.
"""

from collections.abc import Callable
from functools import wraps
from typing import Concatenate

from django.conf import settings
from django.http import HttpRequest, HttpResponse

from apps.analytics.domain.page_views import PageVisit
from apps.analytics.domain.signups import sendable_device_id
from apps.analytics.usecases import record_page_view

DEVICE_COOKIE = "symban_did"
# 13 months, the longest the visitor id lives (K207, approval request 235);
# each tracked view starts the count again.
DEVICE_COOKIE_MAX_AGE = 60 * 60 * 24 * 395


def tracks_page_view[**P](
    view: Callable[Concatenate[HttpRequest, P], HttpResponse],
) -> Callable[Concatenate[HttpRequest, P], HttpResponse]:
    """Record a GET that rendered the page (200): a redirect, a 404 or a
    form POST is not a page view."""

    @wraps(view)
    def tracked(request: HttpRequest, *args: P.args, **kwargs: P.kwargs) -> HttpResponse:
        response = view(request, *args, **kwargs)
        if request.method == "GET" and response.status_code == 200:
            device_id = record_page_view.execute(
                _visit(request), request.COOKIES.get(DEVICE_COOKIE)
            )
            if device_id is not None:
                response.set_cookie(
                    DEVICE_COOKIE,
                    device_id,
                    max_age=DEVICE_COOKIE_MAX_AGE,
                    secure=settings.SESSION_COOKIE_SECURE,
                    httponly=True,
                    samesite="Lax",
                )
        return response

    return tracked


def _visit(request: HttpRequest) -> PageVisit:
    headers = request.headers
    return PageVisit(
        path=request.path,
        signed_in=request.user.is_authenticated,
        user_agent=headers.get("User-Agent", ""),
        referer=headers.get("Referer", ""),
        query=request.GET.dict(),
        gpc=headers.get("Sec-GPC", ""),
        dnt=headers.get("DNT", ""),
        purpose=headers.get("Sec-Purpose", ""),
    )


def device_id_of(request: HttpRequest) -> str | None:
    """The visitor's device cookie, for signup_completed (K208): None
    without one of ours or when the browser opted out (Sec-GPC, DNT)."""
    return sendable_device_id(
        request.COOKIES.get(DEVICE_COOKIE),
        gpc=request.headers.get("Sec-GPC", ""),
        dnt=request.headers.get("DNT", ""),
    )

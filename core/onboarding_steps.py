"""`onboarding_step_viewed` on the onboarding assistant's pages (K320): an
explicit decorator, not middleware (CLAUDE.md, "Modeling"), applied in
apps/boards/urls.py, like core.page_views for the public pages. The event
is the use case's (apps/analytics/usecases/record_onboarding_step.py);
this adapter reads the request.

Only a full page counts: a GET that rendered (200) without htmx. The
pages' own checks (the connect and talk screens poll their URL with htmx),
a redirect, a 404 and a form POST are not a step opened.
"""

from collections.abc import Callable
from functools import wraps
from typing import Concatenate

from django.http import HttpRequest, HttpResponse

from apps.agents.domain.connect_apps import CONNECT_APPS
from apps.analytics.domain.onboarding_steps import OnboardingStepView, source_from
from apps.analytics.usecases import record_onboarding_step
from core.workspace import current_actor, current_workspace_id

_APP_KEYS = frozenset(app.key for app in CONNECT_APPS)

type View[**P] = Callable[Concatenate[HttpRequest, P], HttpResponse]


def tracks_onboarding_step[**P](step: str) -> Callable[[View[P]], View[P]]:
    def decorate(view: View[P]) -> View[P]:
        @wraps(view)
        def tracked(request: HttpRequest, *args: P.args, **kwargs: P.kwargs) -> HttpResponse:
            response = view(request, *args, **kwargs)
            if _is_full_page(request, response):
                record_onboarding_step.execute(
                    user_id=current_actor(request).id,
                    workspace_id=current_workspace_id(request),
                    view=_step_view(request, step),
                )
            return response

        return tracked

    return decorate


def _is_full_page(request: HttpRequest, response: HttpResponse) -> bool:
    return (
        request.method == "GET"
        and response.status_code == 200
        and request.headers.get("HX-Request") != "true"
    )


def _step_view(request: HttpRequest, step: str) -> OnboardingStepView:
    """An app outside our list is left out: the query string is the
    person's to type."""
    app = request.GET.get("app", "")
    return OnboardingStepView(
        step=step,
        source=source_from(request.GET.get("from", "")),
        app=app if app in _APP_KEYS else None,
    )

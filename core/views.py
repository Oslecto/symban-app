from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_not_required
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_GET

from apps.accounts.usecases import password_reset_available
from apps.boards.domain.links import board_path
from apps.boards.usecases import list_boards
from apps.workspaces.usecases import get_current_workspace, signup_available
from core import landing, legal
from core.forms import EmailLoginForm
from core.last_board import last_board_id
from core.page_views import tracks_page_view
from core.people import person_from_user
from core.workspace import reachable_board_ids


class LoginView(auth_views.LoginView):
    """Django's LoginView (already @login_not_required) by email, with
    "Forgot password?" only where reset can send its email (K117), and
    "Create account" only while sign-up is open (K166.2)."""

    template_name = "core/login.html"
    authentication_form = EmailLoginForm  # type: ignore[assignment]  # AuthenticationForm's interface by email (core/forms.py)

    # Any: Django's context, values of any type.
    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        context["password_reset_available"] = password_reset_available.execute()
        context["signup_available"] = signup_available.execute()
        return context


# The public site (K166.3) for everyone (K183): signed in, "Go to your
# boards" replaces "Sign in" and "Create account". Reading request.user
# touches the session, so the answer already varies on Cookie.
@login_not_required
@require_GET
@tracks_page_view
def home_view(request: HttpRequest) -> HttpResponse:
    base_url = settings.PUBLIC_BASE_URL
    context = {
        "signed_in": request.user.is_authenticated,
        "signup_available": signup_available.execute(),
        "signup_href": reverse("workspaces:signup"),
        "faq": landing.faq(),
        "structured_data": landing.script_json(landing.structured_data(base_url)),
    }
    return render(request, "core/public_home.html", context)


# K337: a landing page of the public site, like the home: for everyone, a
# page view for landing_viewed, and sign-up calls that carry its utm values
# (the owner, request 330) so the sign-up's own landing_viewed names the source.
# No use case and no MCP tool: a page to read, not a user capability (ADR-001).
@login_not_required
@require_GET
@tracks_page_view
def software_factory_view(request: HttpRequest) -> HttpResponse:
    context = {
        "signed_in": request.user.is_authenticated,
        "signup_available": signup_available.execute(),
        "signup_href": f"{reverse('workspaces:signup')}?{urlencode(landing.SOFTWARE_FACTORY_UTM)}",
    }
    return render(request, "core/software_factory.html", context)


# K244: files for crawlers, like healthz: no use case and no MCP tool (they
# are not a user capability, ADR-001), and no database: rendered without
# the request, so no context processor reads the session. Their absolute URLs
# come from PUBLIC_BASE_URL (core/templatetags/site_urls.py).
@login_not_required
@require_GET
def robots_view(request: HttpRequest) -> HttpResponse:
    return HttpResponse(
        render_to_string("core/robots.txt"), content_type="text/plain; charset=utf-8"
    )


@login_not_required
@require_GET
def sitemap_view(request: HttpRequest) -> HttpResponse:
    return HttpResponse(
        render_to_string("core/sitemap.xml"), content_type="application/xml; charset=utf-8"
    )


# K245: the Terms and the Privacy Policy, public. Like robots.txt (K244),
# no use case and no MCP tool: reading a static text is not a user
# capability (ADR-001). Rendered with the request so the header shows who is
# signed in.
@login_not_required
@require_GET
def legal_view(request: HttpRequest, page: str) -> HttpResponse:
    context = {"title": legal.TITLES[page], "text": legal.page_html(page)}
    return render(request, "core/legal.html", context)


# The app's home (K183, before it was `/`): the last board, or the welcome
# assistant (K189) for a workspace without boards.
@require_GET
def my_boards_view(request: HttpRequest) -> HttpResponse:
    person = person_from_user(request.user)
    # LoginRequiredMiddleware already sent whoever is not signed in to log in.
    assert person is not None
    workspace = get_current_workspace.execute(person)
    boards = list_boards.execute(workspace.pk, within=reachable_board_ids(request))
    if not boards:
        return redirect("boards:welcome")
    # Reopen the last board; if it is gone (or the session is new), the first.
    last = last_board_id(request)
    board = next((b for b in boards if b.pk == last), boards[0])
    return redirect(board_path(board.pk, board.name))


# The workspace's Settings hub (K419): its index, the hub's home on a phone.
# Static: each page it lists reads its own data.
@require_GET
def settings_view(request: HttpRequest) -> HttpResponse:
    return render(request, "core/settings/index.html")


@login_not_required
@require_GET
def signed_out_view(request: HttpRequest) -> HttpResponse:
    # LogoutView redirects here (LOGOUT_REDIRECT_URL) instead of rendering, so
    # refreshing this page is a GET, not a second logout POST.
    return render(request, "core/signed_out.html")


@login_not_required
@require_GET
def healthz_view(request: HttpRequest) -> HttpResponse:
    # Returns 200 without hitting the DB — used by the platform to check the
    # process is alive and responding. Kept light: no queries.
    return HttpResponse("ok", content_type="text/plain")


# K214 D3: Django renders the 400 and the CSRF failure with the request, so
# the context processors read the session and the database. These render
# their page without the request, like Django's own 500, so they work with
# the database down and never show the request's details.
def bad_request_view(request: HttpRequest, exception: Exception) -> HttpResponse:
    return HttpResponseBadRequest(render_to_string("400.html"))


def csrf_failure_view(request: HttpRequest, reason: str = "") -> HttpResponse:
    return HttpResponseForbidden(render_to_string("403_csrf.html"))

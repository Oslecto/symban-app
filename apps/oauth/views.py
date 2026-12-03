"""OAuth endpoints for /mcp (K107): django-oauth-toolkit's views, narrowed
to what this server allows, served only while OAuth is on."""

import json
from collections.abc import Callable
from functools import wraps
from typing import Any, ClassVar

from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_safe
from oauth2_provider.views import (
    AuthorizationView,
    DynamicClientRegistrationManagementView,
    DynamicClientRegistrationView,
    OAuthProtectedResourceMetadataView,
    OAuthServerMetadataView,
    RevokeTokenView,
    TokenView,
)

from apps.oauth.domain.clients import (
    authorization_request_problem,
    connection_label,
    redirect_host,
    with_issuer,
)
from apps.oauth.domain.exceptions import (
    InvalidClientMetadata,
    NoCodeIssued,
    RegistrationQuotaExceeded,
    UnknownClient,
)
from apps.oauth.usecases import admit_client_registration, approve_connection
from apps.workspaces.usecases import get_current_workspace
from core.people import person_from_user
from core.workspace import current_actor, current_workspace_id

View = Callable[..., HttpResponse]
# Never shown inside another site's frame (D17): the consent screen is the
# one page a clickjacking attack would want under the person's cursor.
NO_FRAMING = "frame-ancestors 'none'"


def when_enabled(view: View) -> View:
    """404 while there is no public base URL (oauth.I001): with no issuer
    there is no OAuth server to talk to. `wraps` keeps the toolkit's
    csrf_exempt and login_not_required marks on the wrapper. Any: the
    view's URL arguments."""

    @wraps(view)
    def guarded(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not settings.PUBLIC_BASE_URL:
            raise Http404
        return view(request, *args, **kwargs)

    return guarded


# The toolkit marks its dispatch login_not_required and signs the person in
# itself (LoginRequiredMixin, keeping the query in `next`); overriding
# dispatch below drops that mark, so it is put back here.
@method_decorator(login_not_required, name="dispatch")
class ConsentView(AuthorizationView):
    """The authorization endpoint (K107 D11, D15, D17, D18): the toolkit's
    code flow (client, exact redirect URI and PKCE S256 checked by it),
    plus the checks it lacks, the consent screen, and the connection
    written when the person approves."""

    template_name = "oauth/authorize.html"

    def dispatch(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        response: HttpResponse = super().dispatch(request, *args, **kwargs)
        response["Content-Security-Policy"] = NO_FRAMING
        response["X-Frame-Options"] = "DENY"
        return response

    def get(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        # Consent every time (Design 4/5, review of #193): the toolkit lets
        # the client ask for approval_prompt=auto and skip the screen when it
        # already holds a live token. Only REQUEST_APPROVAL_PROMPT="force"
        # counts: the same request without the parameter, once.
        if "approval_prompt" in request.GET:
            query = request.GET.copy()
            query.pop("approval_prompt")
            return redirect(f"{request.path}?{query.urlencode()}")
        problem = authorization_request_problem(
            request.GET.get("state", ""),
            request.GET.get("redirect_uri", ""),
            request.GET.getlist("resource"),
            settings.PUBLIC_BASE_URL,
            request.GET.get("code_challenge_method", ""),
        )
        if problem is not None:
            return self._invalid(problem)
        response: HttpResponse = super().get(request, *args, **kwargs)
        return response

    def form_valid(self, form: Any) -> HttpResponse:
        # The hidden fields come back from the browser: check them again.
        data = form.cleaned_data
        problem = authorization_request_problem(
            data.get("state") or "",
            data.get("redirect_uri") or "",
            (data.get("resource") or "").split(),
            settings.PUBLIC_BASE_URL,
            data.get("code_challenge_method") or "",
        )
        if problem is not None:
            return self._invalid(problem)
        try:
            response: HttpResponse = super().form_valid(form)
        except ObjectDoesNotExist:
            # The toolkit looks the posted client_id up with .get(): a
            # tampered one would be a 500.
            return self._invalid(str(UnknownClient()))
        return response

    def create_authorization_response(
        self, request: HttpRequest, scopes: str, credentials: dict[str, Any], allow: bool
    ) -> Any:
        """The toolkit validates the request (client, redirect URI, scope,
        PKCE) and stores the code; only then is the connection written, for
        the client it validated, in the same transaction (review of #193): a
        refused or tampered approval leaves no connection and publishes
        nothing, and a failed approval leaves no code. Whether a code was
        issued is read from the stored grant, never from the redirect URL (a
        registered redirect may carry its own "code"). Any: the toolkit's
        (uri, headers, body, status) tuple."""
        started = timezone.now()
        result = None
        try:
            with transaction.atomic():
                result = super().create_authorization_response(request, scopes, credentials, allow)
                if allow:
                    approve_connection.execute(
                        current_workspace_id(request),
                        credentials["client_id"],
                        current_actor(request),
                        code_since=started,
                    )
        except NoCodeIssued:
            pass  # the toolkit's own answer (an error redirect) stands
        return result

    def redirect(self, redirect_to: str, application: Any) -> HttpResponse:
        # RFC 9207 `iss` on every redirect back, errors (access_denied)
        # included; the toolkit adds it on success only.
        response: HttpResponse = super().redirect(
            with_issuer(redirect_to, settings.PUBLIC_BASE_URL), application
        )
        return response

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context: dict[str, Any] = super().get_context_data(**kwargs)
        if "redirect_uri" in kwargs:
            context["redirect_host"] = redirect_host(kwargs["redirect_uri"])
            # Registered by anyone: cut, and without bidi or invisible tricks.
            context["client_name"] = connection_label(kwargs["application"].name)
            person = person_from_user(self.request.user)
            assert person is not None  # LoginRequiredMixin ran first
            context["workspace"] = get_current_workspace.execute(person)
        return context

    def _invalid(self, description: str) -> HttpResponse:
        error = {"error": "invalid_request", "description": description}
        response: HttpResponse = self.render_to_response({"error": error}, status=400)
        return response


class RegisterView(DynamicClientRegistrationView):
    """RFC 7591 registration, open to anyone (an MCP client has no session),
    within the limits of admit_client_registration (D14, D16). The toolkit
    parses and stores the client."""

    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        try:
            metadata = json.loads(request.body)
        except ValueError:
            metadata = None
        if isinstance(metadata, dict):
            try:
                admit_client_registration.execute(metadata)
            except InvalidClientMetadata as error:
                return _registration_error(error.error, str(error), 400)
            except RegistrationQuotaExceeded as error:
                response = _registration_error("temporarily_unavailable", str(error), 429)
                response["Retry-After"] = "3600"
                return response
        # Not a JSON object: the toolkit answers invalid_client_metadata.
        answer: HttpResponse = super().post(request, *args, **kwargs)
        return answer


class ClientConfigurationView(DynamicClientRegistrationManagementView):
    """RFC 7592, read only: a client may read its registration back, but not
    change its redirect URIs past admit_client_registration, nor delete
    itself from under the connection that names it (405, as RFC 7592 allows)."""

    http_method_names: ClassVar[list[str]] = ["get"]


def _registration_error(error: str, description: str, status: int) -> JsonResponse:
    return JsonResponse({"error": error, "error_description": description}, status=status)


# RFC 8414 and RFC 9728 (both the root and the /mcp path-inserted form).
server_metadata = when_enabled(OAuthServerMetadataView.as_view())
resource_metadata = when_enabled(OAuthProtectedResourceMetadataView.as_view())
authorize = when_enabled(ConsentView.as_view())
register = when_enabled(RegisterView.as_view())
client_configuration = when_enabled(ClientConfigurationView.as_view())
# RFC 6749 token endpoint: authorization_code (PKCE S256) and refresh_token.
token = when_enabled(TokenView.as_view())
# RFC 7009: revokes the one token presented; the connection stays.
revoke = when_enabled(RevokeTokenView.as_view())


# csrf_exempt: the view answers only GET and HEAD, which change nothing, and
# without it CSRF refuses a POST with 403 before require_safe can say 405.
@csrf_exempt
@login_not_required
@require_safe
def mcp_registry_auth(request: HttpRequest) -> HttpResponse:
    """The public key the official MCP registry checks before it lets the
    domain publish under app.symban (K327). The registry wants a plain 200
    with the record lines and fails on a redirect or an HTML page, so an
    unset value is a 404, never an empty 200."""
    record = settings.MCP_REGISTRY_AUTH.strip()
    if not record:
        raise Http404
    return HttpResponse(record, content_type="text/plain; charset=utf-8")

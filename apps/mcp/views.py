"""MCP Streamable HTTP endpoint (`/mcp`).

Every POST carries one JSON-RPC message and gets one `application/json`
answer, or 202 with no body for a notification. The server never opens an
SSE stream and keeps no session, which the transport allows; that is what
lets a synchronous view and the synchronous ORM serve it, under WSGI or ASGI
(decision on #10).
"""

import json
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseForbidden,
    HttpResponseNotAllowed,
    JsonResponse,
)
from django.http.request import validate_host
from django.views.decorators.csrf import csrf_exempt

from apps.agents.domain.exceptions import AgentNotFound, InvalidToken
from apps.mcp import auth
from apps.mcp.protocol import INVALID_REQUEST, PARSE_ERROR, handle_message
from apps.mcp.tools.registry import TOOLS
from apps.oauth.domain.discovery import bearer_challenge
from core import request_credential

BEARER_PREFIX = "Bearer "
MISSING_TOKEN = "Missing token. Send it as 'Authorization: Bearer <token>'."
# K85: add_attachment sends up to 5 MB as base64 (~6.7 MB) inside the
# JSON-RPC message. Only this view reads that much; every other one keeps
# Django's DATA_UPLOAD_MAX_MEMORY_SIZE (2.5 MB).
MAX_BODY_BYTES = 8 * 1024 * 1024
BODY_TOO_LARGE = "Request body too large (max 8 MB)."


def _raw_token(request: HttpRequest) -> str | None:
    """The token from the Authorization header, the only accepted form: a token
    in the URL (query string or path) leaks into proxy and access logs."""
    header = request.headers.get("Authorization", "")
    if header.startswith(BEARER_PREFIX):
        return header.removeprefix(BEARER_PREFIX).strip()
    return None


def _is_foreign_origin(request: HttpRequest) -> bool:
    # Required by MCP Streamable HTTP against DNS rebinding. Server-to-server
    # clients send no Origin and pass.
    origin = request.headers.get("Origin")
    if origin is None:
        return False
    return not validate_host(urlsplit(origin).hostname or "", settings.ALLOWED_HOSTS)


def _body(request: HttpRequest) -> bytes | None:
    """The request body, or None above MAX_BODY_BYTES.

    A declared length up to Django's 2.5 MB: `request.body`, which
    McpTimeoutMiddleware already buffered before the deadline started (same
    condition as its `_rpc_call`). The buffer outlives the request's stream,
    which the server closes once a 503 goes out, so a call that timed out
    before reading its body still finishes (K262). Otherwise the stream,
    since `request.body` enforces the global 2.5 MB limit; at most one byte
    past the limit is read, whatever Content-Length claims."""
    declared = request.META.get("CONTENT_LENGTH") or ""
    # A byte count, not an id (no cap, 0 allowed): ASCII digits only, since
    # "²".isdigit() is True and int("²") raises (K192).
    length = int(declared) if declared.isascii() and declared.isdigit() else None
    if length is not None and length <= settings.DATA_UPLOAD_MAX_MEMORY_SIZE:
        return request.body
    if length is not None and length > MAX_BODY_BYTES:
        return None
    body = request.read(MAX_BODY_BYTES + 1)
    return None if len(body) > MAX_BODY_BYTES else body


def _unauthorized(message: str, *, invalid_token: bool = False) -> HttpResponse:
    # A plain JSON body, not JSON-RPC: the message was never read, so there
    # is no request id to answer. The challenge follows RFC 6750 and, with
    # OAuth on, points at the resource metadata (RFC 9728, K107 D9): all a
    # client holding only the URL needs to find where to sign in. A client
    # with a static token ignores it.
    response = JsonResponse({"error": message}, status=401)
    response["WWW-Authenticate"] = bearer_challenge(
        settings.PUBLIC_BASE_URL, invalid_token=invalid_token
    )
    return response


# CSRF-exempt because the caller is an agent, not a browser session: every
# request is authenticated by its Bearer token below (an agent token, a
# workspace token, K31.1, or an OAuth access token, K107), and a request without a valid token gets 401
# before anything runs (CLAUDE.md, "Obvious security").
@csrf_exempt
@login_not_required
def mcp_view(request: HttpRequest) -> HttpResponse:
    if _is_foreign_origin(request):
        return HttpResponseForbidden()
    raw_token = _raw_token(request)
    if not raw_token:
        return _unauthorized(MISSING_TOKEN)
    try:
        session = auth.open_session(raw_token)
    except (InvalidToken, AgentNotFound):
        # AgentNotFound only when the agent is deleted mid-request; to the
        # caller its token is as dead as a revoked one.
        return _unauthorized(str(InvalidToken()), invalid_token=True)
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    body = _body(request)
    if body is None:
        too_large = {"code": INVALID_REQUEST, "message": BODY_TOO_LARGE}
        return JsonResponse({"jsonrpc": "2.0", "id": None, "error": too_large}, status=413)
    try:
        message = json.loads(body)
    except ValueError:
        parse_error = {"code": PARSE_ERROR, "message": "Parse error"}
        return JsonResponse({"jsonrpc": "2.0", "id": None, "error": parse_error}, status=400)
    with request_credential.bound(session.auth):
        answer = handle_message(message, session, TOOLS)
    if answer is None:
        return HttpResponse(status=202)
    return JsonResponse(answer)

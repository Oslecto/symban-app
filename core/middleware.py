"""Technical cross-cutting middleware (no business rules here)."""

import asyncio
import json
import logging
import os
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from asgiref.sync import iscoroutinefunction, markcoroutinefunction
from django.conf import settings
from django.contrib.auth.middleware import LoginRequiredMiddleware
from django.contrib.auth.views import redirect_to_login
from django.core.handlers.asgi import ASGIRequest
from django.db import connection, connections
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    HttpResponsePermanentRedirect,
    JsonResponse,
)
from django.shortcuts import resolve_url
from django.urls import reverse

from apps.boards.domain.exceptions import BoardArchived
from core import reach
from core.workspace import current_viewer

logger = logging.getLogger(__name__)


class CanonicalHostMiddleware:
    """`www.<host of PUBLIC_BASE_URL>` answers 301 to PUBLIC_BASE_URL, with
    the same path and query string (K246). Any other host goes on as usual;
    with no PUBLIC_BASE_URL nothing is redirected.

    Why here and not ALLOWED_HOSTS: Django has no "strip www" (PREPEND_WWW
    only adds it), and listing www would open one more CSRF origin for no
    use. So www stays out of ALLOWED_HOSTS, and this runs first in
    MIDDLEWARE: it reads the raw Host header, never request.get_host()
    (which would refuse www with a 400), and a redirect takes no
    concurrency slot. Pure and cheap, so sync and async alike.
    """

    sync_capable = True
    async_capable = True

    # Any: Django hands a sync or an async callable (see ConcurrencyLimitMiddleware).
    def __init__(self, get_response: Callable[[HttpRequest], Any]) -> None:
        self.get_response = get_response
        self.is_async = iscoroutinefunction(get_response)
        if self.is_async:
            markcoroutinefunction(self)

    def __call__(self, request: HttpRequest) -> HttpResponseBase | Awaitable[HttpResponseBase]:
        if self.is_async:
            return self._acall(request)
        redirect = _www_redirect(request)
        if redirect is not None:
            return redirect
        response: HttpResponseBase = self.get_response(request)
        return response

    async def _acall(self, request: HttpRequest) -> HttpResponseBase:
        redirect = _www_redirect(request)
        if redirect is not None:
            return redirect
        response: HttpResponseBase = await self.get_response(request)
        return response


def _www_redirect(request: HttpRequest) -> HttpResponsePermanentRedirect | None:
    base_url = settings.PUBLIC_BASE_URL
    if not base_url:
        return None
    host = request.META.get("HTTP_HOST", "").rsplit(":", 1)[0].lower()
    if host != f"www.{urlsplit(base_url).hostname}":
        return None
    return HttpResponsePermanentRedirect(base_url + request.get_full_path())


class McpTimeoutMiddleware:
    """An /mcp request still running after settings.MCP_REQUEST_TIMEOUT_SECONDS
    gets HTTP 503 with Retry-After and a JSON-RPC error (K243). The deadline
    counts the wait for a concurrency slot too, so it sits before
    ConcurrencyLimitMiddleware.

    Why 503 and not a tool error (isError): isError tells the agent "invalid
    input, do not repeat"; a 5xx is the transient failure the MCP
    instructions say to retry with the same event_id, whose replay returns
    the original result once the late call commits.

    The work is not cancelled, it cannot be: the sync view runs in a thread
    of its own. It runs on under asyncio.shield, and its slot (and with it
    its database connection) comes back only when it ends, so workers x slots
    still bounds the connections when the database is what is slow.

    Only /mcp: the other pages keep no deadline (K243, D6). Async only, on
    purpose: below it the chain is sync (ServerTimingMiddleware), so Django
    would otherwise run this in the request's thread, where nothing can
    wait on that thread. Django runs the sync chain below through
    sync_to_async, and under WSGI (the sync test client) wraps this in
    async_to_sync; there the request's own thread does the work and could
    not answer before it ends, so only an ASGIRequest gets the deadline.
    """

    sync_capable = False
    async_capable = True

    # Any: Django hands the rest of the chain already wrapped as async.
    def __init__(self, get_response: Callable[[HttpRequest], Awaitable[Any]]) -> None:
        self.get_response = get_response
        markcoroutinefunction(self)

    async def __call__(self, request: HttpRequest) -> HttpResponseBase:
        if request.path != MCP_PATH or not isinstance(request, ASGIRequest):
            response: HttpResponseBase = await self.get_response(request)
            return response
        call = _rpc_call(request)
        deadline = settings.MCP_REQUEST_TIMEOUT_SECONDS
        work = asyncio.ensure_future(self.get_response(request))
        try:
            return await asyncio.wait_for(asyncio.shield(work), timeout=deadline)
        except TimeoutError:
            logger.warning(
                "MCP request timed out after %g s, still running: path=%s method=%s tool=%s pid=%s",
                deadline,
                request.path,
                call.method,
                call.tool,
                os.getpid(),
            )
            return _timed_out(call.id, deadline)


MCP_PATH = "/mcp"
# JSON-RPC "Internal error": the server failed, not the request.
_INTERNAL_ERROR = -32603


@dataclass(frozen=True)
class _RpcCall:
    """What the timeout answer and its log need of a JSON-RPC message."""

    id: str | int | None = None
    method: str | None = None
    tool: str | None = None


def _rpc_call(request: HttpRequest) -> _RpcCall:
    """The message's id, method and tool name, read before the view runs: if
    the request times out, the view may not have read them yet. Bodies above
    Django's in-memory limit (only add_attachment's) or without a declared
    length are not read here, and their 503 carries a null id. The view
    reads the buffered body (apps.mcp.views._body), which survives the
    stream being closed after a 503 (K262)."""
    declared = request.META.get("CONTENT_LENGTH") or ""
    # A byte count, not an id (no cap, 0 allowed): ASCII digits only, since
    # "²".isdigit() is True and int("²") raises (K192).
    readable = declared.isascii() and declared.isdigit()
    if not readable or int(declared) > settings.DATA_UPLOAD_MAX_MEMORY_SIZE:
        return _RpcCall()
    try:
        message = json.loads(request.body)
    except ValueError:
        return _RpcCall()
    if not isinstance(message, dict):
        return _RpcCall()
    rpc_id, method, params = message.get("id"), message.get("method"), message.get("params")
    tool = params.get("name") if isinstance(params, dict) else None
    return _RpcCall(
        id=rpc_id if isinstance(rpc_id, str | int) and not isinstance(rpc_id, bool) else None,
        method=method if isinstance(method, str) else None,
        tool=tool if isinstance(tool, str) else None,
    )


def _timed_out(rpc_id: str | int | None, deadline: float) -> JsonResponse:
    message = (
        f"Request timed out on the server after {deadline:g} s; retry (same event_id for writes)."
    )
    error = {"code": _INTERNAL_ERROR, "message": message}
    return JsonResponse(
        {"jsonrpc": "2.0", "id": rpc_id, "error": error}, status=503, headers={"Retry-After": "1"}
    )


class ConcurrencyLimitMiddleware:
    """At most settings.WEB_MAX_CONCURRENT_REQUESTS requests of this process
    run at once; the others wait their turn (none is refused).

    Why (K38.1, review K43): under ASGI each request runs its sync view in a
    thread of its own, and each thread opens its own Postgres connection, so
    a burst of requests could open as many connections as it has requests.
    Bounding requests bounds connections: web connections <= workers x
    limit. Chosen over uvicorn's --limit-concurrency (it counts the
    board's WebSockets too, and answers 503 instead of queueing). Since
    K84.1 the web also pools its connections (DB_POOL_MAX_SIZE, sized from
    this limit by scripts/entrypoint.sh): this limit still keeps requests
    from queueing on the pool. WebSockets do not pass through here.

    After CanonicalHostMiddleware and McpTimeoutMiddleware, so a waiting
    request holds nothing yet and an /mcp one still gets its 503 in time.
    Django builds it sync, under ASGI too, because ServerTimingMiddleware
    below is sync: a thread semaphore held by the request's thread (K243).
    The async path serves a chain with nothing sync below it.
    """

    sync_capable = True
    async_capable = True

    # Any: Django hands a sync or an async callable, and which one is only
    # known at run time (is_async below).
    def __init__(self, get_response: Callable[[HttpRequest], Any]) -> None:
        self.get_response = get_response
        limit = settings.WEB_MAX_CONCURRENT_REQUESTS
        self.is_async = iscoroutinefunction(get_response)
        if self.is_async:
            markcoroutinefunction(self)
            self.async_slots = asyncio.Semaphore(limit)
        else:
            self.sync_slots = threading.BoundedSemaphore(limit)

    def __call__(self, request: HttpRequest) -> HttpResponse | Awaitable[HttpResponse]:
        if self.is_async:
            return self._acall(request)
        with self.sync_slots:
            open_before = _open_connections()
            try:
                response: HttpResponse = self.get_response(request)
                return response
            finally:
                _return_connections(open_before)

    async def _acall(self, request: HttpRequest) -> HttpResponse:
        async with self.async_slots:
            response: HttpResponse = await self.get_response(request)
            return response


def _return_connections(open_before: frozenset[str]) -> None:
    """Django's close_old_connections, run on the request's own thread
    whatever happens to request_finished (SYMBAN-C).

    Why: asgiref 3.13 can make request_finished raise before any receiver
    runs when the client leaves at the wrong instant
    (https://github.com/django/asgiref/issues/621), so Django's
    close_old_connections never runs and the thread's pooled connection is
    never put back: the pool loses the slot until the worker recycles. On
    the normal path request_finished runs it again, a no-op by then.
    Remove once asgiref ships the fix
    (https://github.com/django/asgiref/pull/623).

    Only the connections the request opened are its to return (K389). One
    already open when the request began belongs to whoever opened it: a
    test's transaction (closing it would break the transaction, which is
    why Django's test client unhooks close_old_connections from the request
    signals), a connection an earlier test left open on the same pytest
    worker (touching it trips pytest-django's database blocker in a test
    without database access), or Django's persistent connection under WSGI,
    which close_old_connections handles on its own path. Under ASGI every
    request runs in a thread of its own, so its connection starts closed
    and the one it opens is still returned.
    """
    for conn in connections.all(initialized_only=True):
        if conn.alias not in open_before:
            conn.close_if_unusable_or_obsolete()


def _open_connections() -> frozenset[str]:
    """The aliases whose connection is open on this thread right now."""
    return frozenset(
        conn.alias for conn in connections.all(initialized_only=True) if conn.connection is not None
    )


class _QueryTimer:
    """A connection.execute_wrapper that adds up the time and number of the
    queries it lets through."""

    def __init__(self) -> None:
        self.seconds = 0.0
        self.count = 0

    # Any: the wrapper protocol passes the cursor's own execute and its args.
    def __call__(
        self, execute: Callable[..., Any], sql: str, params: Any, many: bool, context: Any
    ) -> Any:
        start = time.perf_counter()
        try:
            return execute(sql, params, many, context)
        finally:
            self.seconds += time.perf_counter() - start
            self.count += 1


class ServerTimingMiddleware:
    """Adds `Server-Timing: app;dur=<ms>, db;dur=<ms>;desc="<n> queries"` to
    every response (K84.1), so the time a request takes on the server, and
    how much of it is the database, shows in the browser's DevTools in
    production too.

    Only durations and a count: never SQL, parameters or names, as anyone
    who can load a page sees the header. Sync only, on purpose: every view
    is sync, and under ASGI Django runs this and the view in the same thread
    for the request, which owns the connection the timer wraps.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        timer = _QueryTimer()
        start = time.perf_counter()
        with connection.execute_wrapper(timer):
            response = self.get_response(request)
        app_ms = (time.perf_counter() - start) * 1000
        db_ms = timer.seconds * 1000
        response["Server-Timing"] = (
            f'app;dur={app_ms:.1f}, db;dur={db_ms:.1f};desc="{timer.count} queries"'
        )
        return response


class HtmxLoginRequiredMiddleware(LoginRequiredMiddleware):
    """Django's LoginRequiredMiddleware, but an htmx request without a session
    gets `401` with `HX-Redirect` to the login (K214.2, D5).

    Why: htmx's XHR follows the usual 302 by itself and swaps the login page
    into the part of the screen it asked for. HX-Redirect makes htmx load the
    login as the whole page instead, and `next` is the page the person is on
    (htmx's HX-Current-URL), not the fragment's URL. Only its path is kept,
    so `next` stays on this site; the login view checks it again. 401, not
    200: the board's own fetch() calls (tasks/live.js) send HX-Request too
    and read it as "signed out".
    """

    def process_view(
        self,
        request: HttpRequest,
        view_func: Callable[..., HttpResponseBase],
        view_args: tuple[Any, ...],
        view_kwargs: dict[Any, Any],
    ) -> HttpResponseBase | None:
        response = super().process_view(request, view_func, view_args, view_kwargs)
        if response is None or request.headers.get("HX-Request") != "true":
            return response
        current = urlsplit(request.headers.get("HX-Current-URL", ""))
        page = current.path + (f"?{current.query}" if current.query else "")
        login = redirect_to_login(
            page or request.get_full_path(),
            resolve_url(self.get_login_url(view_func)),
            self.get_redirect_field_name(view_func),
        )
        return HttpResponse(status=401, headers={"HX-Redirect": login.url})


class BoardArchivedMiddleware:
    """A write on an archived board (K157.4) refused by any view's use case
    goes to that board's settings, which say it is archived and offer
    Restore (K157.5), instead of a 500.

    One translation for every write view: each of them can reach the
    refusal (a stale tab on a board archived meanwhile), and the answer does
    not depend on which write it was. The rule stays in the use cases
    (check_acting_board); this only turns their exception into HTTP. A form
    post is redirected (303); an htmx or fetch() request (HX-Request) gets
    409 with the message as text, which the board's drag shows as a toast,
    and HX-Redirect, which htmx follows.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        return self.get_response(request)

    def process_exception(self, request: HttpRequest, exception: Exception) -> HttpResponse | None:
        if not isinstance(exception, BoardArchived):
            return None
        settings_url = reverse("boards:settings_general", args=[exception.board_id])
        if request.headers.get("HX-Request") == "true":
            return HttpResponse(
                str(exception),
                status=409,
                content_type="text/plain; charset=utf-8",
                headers={"HX-Redirect": settings_url},
            )
        return HttpResponse(status=303, headers={"Location": settings_url})


class BoardReachMiddleware:
    """A signed-in request whose URL names something that does not exist or
    is on a board the person does not open gets 404 before the view runs
    (K395.4): core/reach.py has the table of argument names and the checks.
    Bare for htmx and the board's fetch() calls (HX-Request), which read
    the status only, as the live polls answered before.

    Secure by default, like the sign-in above: a view added later is
    covered by its arguments' names, and core/test_reach walks every route
    to prove it. A view without sign-in (@login_not_required) has no person
    to check: core.reach.PUBLIC lists those that take an id.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        return self.get_response(request)

    def process_view(
        self,
        request: HttpRequest,
        view_func: Callable[..., HttpResponseBase],
        view_args: tuple[Any, ...],
        view_kwargs: dict[str, Any],
    ) -> HttpResponse | None:
        if getattr(view_func, "login_required", True) is False:
            return None
        if not request.user.is_authenticated or not reach.names_anything(view_kwargs):
            return None
        try:
            reach.check_url(current_viewer(request), view_kwargs)
        except Http404:
            if request.headers.get("HX-Request") == "true":
                return HttpResponse(status=404)
            raise
        return None

import asyncio
import json
import logging
import re
import threading
import time
from collections.abc import Awaitable, Iterator
from typing import Any, cast

import pytest
from asgiref.current_thread_executor import CurrentThreadExecutor
from asgiref.sync import AsyncToSync, ThreadSensitiveContext, sync_to_async
from asgiref.testing import ApplicationCommunicator
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_not_required
from django.core.asgi import get_asgi_application
from django.db import connection
from django.db.backends.postgresql.base import DatabaseWrapper as PostgresDatabaseWrapper
from django.http import HttpRequest, HttpResponse
from django.test import AsyncRequestFactory, Client, RequestFactory, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import path
from psycopg_pool import ConnectionPool

from core.middleware import (
    CanonicalHostMiddleware,
    ConcurrencyLimitMiddleware,
    McpTimeoutMiddleware,
)


class Gauge:
    """How many requests are inside the view at once, at most."""

    def __init__(self) -> None:
        self.now = 0
        self.peak = 0
        self.lock = threading.Lock()

    def enter(self) -> None:
        with self.lock:
            self.now += 1
            self.peak = max(self.peak, self.now)

    def leave(self) -> None:
        with self.lock:
            self.now -= 1


def request() -> HttpRequest:
    return RequestFactory().get("/")


@pytest.mark.unit
class TestConcurrencyLimit:
    @override_settings(WEB_MAX_CONCURRENT_REQUESTS=3)
    def test_async_requests_beyond_the_limit_wait_their_turn(self) -> None:
        gauge = Gauge()

        async def view(_: HttpRequest) -> HttpResponse:
            gauge.enter()
            await asyncio.sleep(0.02)
            gauge.leave()
            return HttpResponse("ok")

        middleware = ConcurrencyLimitMiddleware(view)

        async def burst() -> list[HttpResponse]:
            calls = [cast(Awaitable[HttpResponse], middleware(request())) for _ in range(20)]
            return await asyncio.gather(*calls)

        responses = asyncio.run(burst())

        assert [r.status_code for r in responses] == [200] * 20
        assert gauge.peak == 3

    @override_settings(WEB_MAX_CONCURRENT_REQUESTS=2)
    def test_sync_requests_beyond_the_limit_wait_their_turn(self) -> None:
        gauge = Gauge()

        def view(_: HttpRequest) -> HttpResponse:
            gauge.enter()
            time.sleep(0.02)
            gauge.leave()
            return HttpResponse("ok")

        middleware = ConcurrencyLimitMiddleware(view)
        threads = [threading.Thread(target=middleware, args=(request(),)) for _ in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert gauge.peak == 2


def rpc_post(message: object, path: str = "/mcp") -> HttpRequest:
    """An ASGI request, the only kind the deadline applies to."""
    body = json.dumps(message)
    return AsyncRequestFactory().post(path, data=body, content_type="application/json")


TOOL_CALL = {
    "jsonrpc": "2.0",
    "id": 42,
    "method": "tools/call",
    "params": {"name": "list_my_inbox", "arguments": {"secret": "do-not-log"}},
}
TIMED_OUT = {
    "code": -32603,
    "message": "Request timed out on the server after 0.2 s; retry (same event_id for writes).",
}


async def answer(middleware: McpTimeoutMiddleware, request: HttpRequest) -> HttpResponse:
    """The middleware's response; a hang fails the test instead of blocking it."""
    response = cast(Awaitable[HttpResponse], middleware(request))
    return await asyncio.wait_for(response, timeout=2)


async def drain() -> None:
    """Wait for the work the middleware left running after its 503, so the
    loop does not cancel it when the test ends."""
    await asyncio.gather(*(asyncio.all_tasks() - {asyncio.current_task()}))


@pytest.mark.unit
class TestMcpTimeout:
    """K243 (S1): an /mcp request still running after the deadline gets a
    503 the agent retries, while its work runs on to the end."""

    @pytest.fixture(autouse=True)
    def short_deadline(self, settings: Any) -> None:
        settings.MCP_REQUEST_TIMEOUT_SECONDS = 0.2

    def test_a_slow_mcp_request_gets_a_retryable_503_in_time(self) -> None:
        release = asyncio.Event()
        finished: list[bool] = []

        async def view(_: HttpRequest) -> HttpResponse:
            await release.wait()
            finished.append(True)
            return HttpResponse("late")

        middleware = McpTimeoutMiddleware(view)

        async def call() -> tuple[HttpResponse, float, bool]:
            start = time.perf_counter()
            response = await answer(middleware, rpc_post(TOOL_CALL))
            elapsed = time.perf_counter() - start
            done_at_503 = bool(finished)
            release.set()
            await drain()
            return response, elapsed, done_at_503

        response, elapsed, done_at_503 = asyncio.run(call())

        assert elapsed < 1
        assert response.status_code == 503
        assert response["Retry-After"] == "1"
        assert json.loads(response.content) == {"jsonrpc": "2.0", "id": 42, "error": TIMED_OUT}
        # Not cancelled: the work went on after the 503 and finished.
        assert (done_at_503, finished) == (False, [True])

    @override_settings(WEB_MAX_CONCURRENT_REQUESTS=1, MCP_REQUEST_TIMEOUT_SECONDS=0.3)
    def test_the_slot_comes_back_only_when_the_slow_work_ends(self) -> None:
        release = threading.Event()
        entered: list[str] = []

        # The chain as Django builds it under ASGI: the sync middleware and
        # view below run in a thread, through sync_to_async.
        def view(request: HttpRequest) -> HttpResponse:
            name = json.loads(request.body)["method"]
            entered.append(name)
            if name == "tools/call":
                release.wait(timeout=3)
            return HttpResponse(name)

        below = sync_to_async(ConcurrencyLimitMiddleware(view), thread_sensitive=False)
        middleware = McpTimeoutMiddleware(below)

        async def call() -> tuple[int, list[str], HttpResponse]:
            slow = await answer(middleware, rpc_post(TOOL_CALL))
            ping = {"jsonrpc": "2.0", "id": 2, "method": "ping"}
            second = asyncio.ensure_future(answer(middleware, rpc_post(ping)))
            await asyncio.sleep(0.1)
            entered_before_release = list(entered)
            release.set()
            fast = await second
            await drain()
            return slow.status_code, entered_before_release, fast

        slow_status, entered_before_release, fast = asyncio.run(call())

        assert slow_status == 503
        # The 503 did not free the slot: the ping waited for the slow call.
        assert entered_before_release == ["tools/call"]
        assert (fast.status_code, fast.content) == (200, b"ping")

    def test_a_fast_mcp_request_is_untouched(self) -> None:
        expected = HttpResponse("ok")

        async def view(_: HttpRequest) -> HttpResponse:
            return expected

        middleware = McpTimeoutMiddleware(view)

        async def call() -> HttpResponse:
            return await answer(middleware, rpc_post(TOOL_CALL))

        assert asyncio.run(call()) is expected

    def test_other_paths_have_no_deadline(self) -> None:
        async def view(_: HttpRequest) -> HttpResponse:
            await asyncio.sleep(0.4)
            return HttpResponse("slow page")

        middleware = McpTimeoutMiddleware(view)

        async def call() -> HttpResponse:
            return await answer(middleware, rpc_post(TOOL_CALL, "/b/1/"))

        response = asyncio.run(call())

        assert (response.status_code, response.content) == (200, b"slow page")

    def test_logs_the_method_and_tool_but_never_the_arguments(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        release = asyncio.Event()

        async def view(_: HttpRequest) -> HttpResponse:
            await release.wait()
            return HttpResponse("late")

        middleware = McpTimeoutMiddleware(view)

        async def call() -> None:
            await answer(middleware, rpc_post(TOOL_CALL))
            release.set()
            await drain()

        with caplog.at_level(logging.WARNING, logger="core.middleware"):
            asyncio.run(call())

        [record] = caplog.records
        assert record.levelno == logging.WARNING
        message = record.getMessage()
        assert "/mcp" in message and "tools/call" in message and "list_my_inbox" in message
        assert "after 0.2 s" in message
        assert "do-not-log" not in message

    @override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=10)
    def test_a_body_too_large_to_peek_still_reaches_the_view_whole(self) -> None:
        release = asyncio.Event()
        seen: list[bytes] = []

        async def view(request: HttpRequest) -> HttpResponse:
            seen.append(request.read())
            await release.wait()
            return HttpResponse("late")

        middleware = McpTimeoutMiddleware(view)
        request = rpc_post(TOOL_CALL)

        async def call() -> HttpResponse:
            response = await answer(middleware, request)
            release.set()
            await drain()
            return response

        response = asyncio.run(call())

        # Above Django's in-memory limit the middleware does not read the
        # body, so it has no id to echo; the view still gets every byte.
        assert json.loads(response.content)["id"] is None
        assert seen == [json.dumps(TOOL_CALL).encode()]

    def test_a_body_that_is_not_json_rpc_gets_a_null_id(self) -> None:
        release = asyncio.Event()

        async def view(_: HttpRequest) -> HttpResponse:
            await release.wait()
            return HttpResponse("late")

        middleware = McpTimeoutMiddleware(view)

        async def call() -> HttpResponse:
            request = AsyncRequestFactory().post(
                "/mcp", data="[1, 2", content_type="application/json"
            )
            response = await answer(middleware, request)
            release.set()
            await drain()
            return response

        assert json.loads(asyncio.run(call()).content)["id"] is None

    def test_a_unicode_digit_content_length_gets_a_null_id(self) -> None:
        # K192: "²".isdigit() is True and int("²") raised before the view ran.
        release = asyncio.Event()

        async def view(_: HttpRequest) -> HttpResponse:
            await release.wait()
            return HttpResponse("late")

        middleware = McpTimeoutMiddleware(view)
        request = rpc_post(TOOL_CALL)
        request.META["CONTENT_LENGTH"] = "²"

        async def call() -> HttpResponse:
            response = await answer(middleware, request)
            release.set()
            await drain()
            return response

        response = asyncio.run(call())

        assert response.status_code == 503
        assert json.loads(response.content)["id"] is None

    def test_the_wait_for_a_slot_counts_against_the_deadline(self) -> None:
        from django.conf import settings

        order = settings.MIDDLEWARE
        assert order.index("core.middleware.McpTimeoutMiddleware") < order.index(
            "core.middleware.ConcurrencyLimitMiddleware"
        )

    def test_under_wsgi_the_request_passes_through(self) -> None:
        async def view(_: HttpRequest) -> HttpResponse:
            await asyncio.sleep(0.4)
            return HttpResponse("wsgi")

        middleware = McpTimeoutMiddleware(view)
        request = RequestFactory().post("/mcp", data="{}", content_type="application/json")

        response = asyncio.run(answer(middleware, request))

        assert (response.status_code, response.content) == (200, b"wsgi")


SERVER_TIMING = re.compile(r'^app;dur=(\d+\.\d), db;dur=(\d+\.\d);desc="(\d+) queries"$')


@pytest.mark.integration
@pytest.mark.django_db
class TestServerTiming:
    def test_reports_app_and_db_time_with_the_query_count(self, client: Client) -> None:
        user = get_user_model().objects.create_user("timing", "timing@example.com", "pw-timing-1")
        client.force_login(user)
        with CaptureQueriesContext(connection) as queries:
            response = client.get("/boards/")

        match = SERVER_TIMING.match(response.headers.get("Server-Timing", ""))
        assert match, response.headers.get("Server-Timing", "")
        app_ms, db_ms, count = float(match[1]), float(match[2]), int(match[3])
        assert count == len(queries) > 0
        assert 0 < db_ms <= app_ms

    def test_never_carries_the_sql(self, client: Client) -> None:
        user = get_user_model().objects.create_user("timing2", "timing2@example.com", "pw-timing-2")
        client.force_login(user)

        header = client.get("/boards/").headers.get("Server-Timing", "")

        assert "SELECT" not in header.upper()
        assert "auth_user" not in header

    def test_a_request_without_queries_reports_zero(self, client: Client) -> None:
        header = client.get("/healthz").headers.get("Server-Timing", "")

        assert SERVER_TIMING.match(header), header
        assert header.endswith('db;dur=0.0;desc="0 queries"')


@pytest.mark.integration
@pytest.mark.django_db
class TestSignedOutHtmx:
    """K214.2 (D5): an htmx request without a session gets HX-Redirect to the
    login, back to the page it came from, instead of the 302 that htmx would
    follow and swap the login page into a part of the screen."""

    @pytest.fixture(autouse=True)
    def no_debug(self, settings: Any) -> None:
        settings.DEBUG = False

    def test_htmx_request_gets_hx_redirect_back_to_the_current_page(self, client: Client) -> None:
        response = client.post(
            "/t/7/move/",
            headers={"HX-Request": "true", "HX-Current-URL": "http://testserver/b/3/?labels=2"},
        )

        assert response.status_code == 401
        assert response["HX-Redirect"] == "/login/?next=/b/3/%3Flabels%3D2"
        assert "Location" not in response

    def test_htmx_request_without_current_url_goes_back_to_its_own_path(
        self, client: Client
    ) -> None:
        response = client.get("/boards/", headers={"HX-Request": "true"})

        assert response.status_code == 401
        assert response["HX-Redirect"] == "/login/?next=/boards/"

    def test_next_never_points_to_another_host(self, client: Client) -> None:
        response = client.get(
            "/boards/",
            headers={"HX-Request": "true", "HX-Current-URL": "https://evil.example/b/3/"},
        )

        assert response["HX-Redirect"] == "/login/?next=/b/3/"

    def test_a_plain_request_keeps_the_302(self, client: Client) -> None:
        response = client.get("/boards/")

        assert response.status_code == 302
        assert response["Location"] == "/login/?next=/boards/"
        assert "HX-Redirect" not in response

    def test_a_signed_in_htmx_request_is_untouched(self, client: Client) -> None:
        user = get_user_model().objects.create_user("htmx", "htmx@example.com", "pw-htmx-1")
        client.force_login(user)

        response = client.get("/boards/", headers={"HX-Request": "true"})

        # The view itself answered: a person with no workspace yet is sent on.
        assert response.status_code == 302
        assert response["Location"] == "/boards/welcome/"
        assert "HX-Redirect" not in response

    def test_mcp_keeps_its_json_answer(self, client: Client) -> None:
        response = client.post(
            "/mcp", data="{}", content_type="application/json", headers={"HX-Request": "true"}
        )

        assert response["Content-Type"].startswith("application/json")
        assert "HX-Redirect" not in response


@pytest.mark.integration
@pytest.mark.django_db
class TestCanonicalHost:
    """K246: www.<public host> answers 301 to PUBLIC_BASE_URL; www itself is
    not an allowed host."""

    @pytest.fixture(autouse=True)
    def public_symban(self, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = "https://symban.app"
        settings.ALLOWED_HOSTS = ["symban.app"]

    def test_www_redirects_permanently_to_the_public_base_url(self) -> None:
        response = Client().get("/b/1/?x=1", HTTP_HOST="www.symban.app")

        assert response.status_code == 301
        assert response["Location"] == "https://symban.app/b/1/?x=1"

    def test_www_with_a_port_and_uppercase_redirects_too(self) -> None:
        response = Client().get("/healthz", HTTP_HOST="WWW.Symban.app:443")

        assert response.status_code == 301
        assert response["Location"] == "https://symban.app/healthz"

    def test_the_public_host_is_not_redirected(self) -> None:
        response = Client().get("/healthz", HTTP_HOST="symban.app")

        assert response.status_code == 200

    def test_an_unknown_host_is_still_refused(self) -> None:
        response = Client().get("/healthz", HTTP_HOST="evil.example.com")

        assert response.status_code == 400

    def test_no_public_base_url_means_no_redirect(self, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = ""
        response = Client().get("/healthz", HTTP_HOST="www.symban.app")

        assert response.status_code == 400

    def test_www_redirects_under_asgi_too(self) -> None:
        async def view(_: HttpRequest) -> HttpResponse:
            return HttpResponse("ok")

        middleware = CanonicalHostMiddleware(view)
        www = RequestFactory().get("/b/1/", HTTP_HOST="www.symban.app")
        apex = RequestFactory().get("/b/1/", HTTP_HOST="symban.app")

        async def call(request: HttpRequest) -> HttpResponse:
            return await cast(Awaitable[HttpResponse], middleware(request))

        redirect = asyncio.run(call(www))
        passed = asyncio.run(call(apex))

        assert (redirect.status_code, redirect["Location"]) == (301, "https://symban.app/b/1/")
        assert passed.content == b"ok"


# --- SYMBAN-C: a client that leaves mid-request must not keep a pool slot ---


class _Blocking:
    """A sync view's handshake with the test: the thread it runs in and the
    executor that thread serves, a signal once it holds a database
    connection, and the event that lets it end."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.thread: threading.Thread | None = None
        self.executor: CurrentThreadExecutor | None = None


_blocking = _Blocking()


@login_not_required
def _blocking_db_view(request: HttpRequest) -> HttpResponse:
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    _blocking.thread = threading.current_thread()
    # The innermost sync middleware reached the view through async_to_sync
    # (django/core/handlers/base.py), which made this thread serve this
    # executor until the async side of the request ends.
    _blocking.executor = AsyncToSync.executors.current
    _blocking.entered.set()
    _blocking.release.wait(timeout=5)
    return HttpResponse("ok")


urlpatterns = [path("blocking-db/", _blocking_db_view)]


@pytest.fixture
def db_pool(transactional_db: None) -> Iterator[ConnectionPool]:
    """Production's pool (config/settings/base.py), small and empty at start:
    every connection it hands out shows up in its stats. The pool is shared
    by the alias, so the request's thread uses this one. The test's own
    connection was opened before, without the pool; the pool is gone again
    before the database teardown closes it."""
    global _blocking
    _blocking = _Blocking()
    postgres = cast(PostgresDatabaseWrapper, connection)
    options = postgres.settings_dict["OPTIONS"]
    options["pool"] = {"min_size": 0, "max_size": 2, "timeout": 2}
    try:
        yield postgres.pool
    finally:
        postgres.close_pool()
        del options["pool"]


def _checked_out(pool: ConnectionPool) -> int:
    stats = pool.get_stats()
    return stats["pool_size"] - stats["pool_available"]


async def _until_broken(executor: CurrentThreadExecutor) -> None:
    """Wait until the request's async side has ended, which marks its
    executor broken: submit() refuses from then on. Before that, a submitted
    no-op only queues for the request's thread, which is harmless."""
    async with asyncio.timeout(5):
        while True:
            try:
                executor.submit(lambda: None)
            except RuntimeError:
                return
            await asyncio.sleep(0)


ASGI_GET = {
    "type": "http",
    "asgi": {"version": "3.0"},
    "http_version": "1.1",
    "method": "GET",
    "scheme": "http",
    "path": "/blocking-db/",
    "raw_path": b"/blocking-db/",
    "query_string": b"",
    "root_path": "",
    "headers": [(b"host", b"testserver")],
    "client": ("127.0.0.1", 50000),
    "server": ("testserver", 80),
}


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
@pytest.mark.urls(__name__)
class TestClientDisconnectReturnsTheConnection:
    """SYMBAN-C (asgiref#621): the client leaves in the instant after the
    view's async side ended, while the request's thread is still inside
    async_to_sync. SyncToAsync gives up on that thread and copies its
    context, broken executor included, into the handler; request_finished
    then raises RuntimeError before close_old_connections runs, and the
    thread's pooled connection is never put back."""

    def test_the_connection_goes_back_to_the_pool_after_a_disconnect(
        self, db_pool: ConnectionPool, settings: Any
    ) -> None:
        settings.ALLOWED_HOSTS = ["testserver"]
        # Holds the request's thread inside async_to_sync once the view's
        # async side is over: the window production hits by timing alone.
        window = threading.Event()

        handler = get_asgi_application()
        handled: list[BaseException | None] = []

        # ASGIHandler.__call__, plus a record of how handle() ended: the
        # context's exit waits for the request's thread, still held here.
        async def app(scope: Any, receive: Any, send: Any) -> None:
            async with ThreadSensitiveContext():
                try:
                    await handler.handle(scope, receive, send)
                except Exception as error:
                    handled.append(error)
                else:
                    handled.append(None)

        async def until_handled() -> None:
            async with asyncio.timeout(5):
                while not handled:
                    await asyncio.sleep(0)

        async def disconnect_in_the_window() -> BaseException | None:
            communicator = ApplicationCommunicator(app, ASGI_GET)
            await communicator.send_input({"type": "http.request", "body": b""})
            entered = await asyncio.to_thread(_blocking.entered.wait, 5)
            assert entered, "the view never ran"
            executor = _blocking.executor
            assert executor is not None
            # Queued behind the view: the thread runs it right after the view.
            executor.submit(window.wait, 5)
            _blocking.release.set()
            try:
                await _until_broken(executor)
                await communicator.send_input({"type": "http.disconnect"})
                await until_handled()
            finally:
                window.set()
            await communicator.wait(timeout=5)
            return handled[0]

        app_error = asyncio.run(disconnect_in_the_window())
        assert _blocking.thread is not None
        # The request's thread finishes the sync chain, then exits with its
        # executor: past this, nothing else returns the connection.
        _blocking.thread.join(timeout=5)
        assert not _blocking.thread.is_alive()

        assert _checked_out(db_pool) == 0, (
            f"BUG: the request's connection never went back to the pool "
            f"({db_pool.get_stats()}); the app ended with {app_error!r}"
        )


# --- K389: only the connection the request opened is the request's to return ---


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestReturnsOnlyTheRequestsConnection:
    """The sync path returns the connection the request opened (SYMBAN-C),
    never one that was already open when the request began: that one
    belongs to whoever opened it (a test's, a previous test's on the same
    pytest worker, or Django's persistent connection under WSGI).
    Transactional, so no atomic block of the test's holds the connection."""

    def test_a_connection_open_before_the_request_is_left_open(self) -> None:
        connection.ensure_connection()
        opened_before = connection.connection
        # Obsolete: close_if_unusable_or_obsolete would close it now.
        connection.close_at = 0

        response = ConcurrencyLimitMiddleware(lambda _: HttpResponse("ok"))(request())

        assert connection.connection is opened_before
        assert cast(HttpResponse, response).status_code == 200

    def test_a_request_in_a_test_without_database_access_passes(
        self, django_db_blocker: Any
    ) -> None:
        # What a test without django_db inherits from an earlier test on
        # the same pytest worker: an open connection, and access blocked.
        connection.ensure_connection()

        with django_db_blocker.block():
            response = ConcurrencyLimitMiddleware(lambda _: HttpResponse("ok"))(request())

        assert cast(HttpResponse, response).status_code == 200

    def test_a_connection_the_request_opened_is_returned(self) -> None:
        def view(_: HttpRequest) -> HttpResponse:
            connection.ensure_connection()
            return HttpResponse("ok")

        connection.close()

        ConcurrencyLimitMiddleware(view)(request())

        assert connection.connection is None

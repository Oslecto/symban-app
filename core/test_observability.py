import importlib
import inspect
import logging
import random
import re
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest
import sentry_sdk
from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.urls import URLResolver, get_resolver, include, path, resolve
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django_q.exceptions import TimeoutException
from sentry_sdk.types import Event

from apps.agents.domain.tokens import OAUTH_ACCESS_SCHEME, OAUTH_REFRESH_SCHEME, TOKEN_SCHEME
from apps.agents.domain.webhooks import SECRET_SCHEME
from apps.dispatches.gateways import webhook_gateway
from apps.integrations.domain.email import EMAIL_DOMAIN as INBOUND_EMAIL_DOMAIN
from apps.integrations.domain.verification import SECRET_SCHEME as INTEGRATION_SECRET_SCHEME
from core._sentry_helpers import asgi_request, recording_sentry
from core.observability import (
    _INBOUND_ADDRESS,
    before_send,
    init_sentry,
    report_job_failure,
    reports_job_failures,
    smoke_failure,
)

# A made-up token body, never issued.
SECRET_PART = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-_abcde"  # pragma: allowlist secret
AGENT_TOKEN = TOKEN_SCHEME + SECRET_PART


def an_event(**overrides: Any) -> dict[str, Any]:
    """A web event shaped like the ones the Django integration builds."""
    event: dict[str, Any] = {
        "level": "error",
        "transaction": "/password-reset/{uidb64}/{token}/",
        "request": {
            "url": "https://symban.app/password-reset/MQ/cx1a2b-0123456789abcdef/",
            "method": "POST",
            "query_string": "code=oauth-code&state=xyz&next=/boards/1/",
            "cookies": {"sessionid": "s3ss10n", "csrftoken": "csrf"},
            "data": {"password": "hunter2", "client_secret": "cs"},  # pragma: allowlist secret
            "headers": {
                "Host": "symban.app",
                "User-Agent": "Mozilla/5.0",
                "Accept": "text/html",
                "Content-Type": "application/x-www-form-urlencoded",
                "Content-Length": "42",
                "Authorization": f"Bearer {AGENT_TOKEN}",
                "Cookie": "sessionid=s3ss10n",
                "X-Csrftoken": "csrf",
                "Referer": "https://symban.app/oauth/callback?code=oauth-code",
                "X-Forwarded-For": "203.0.113.9",
            },
            "env": {"SERVER_NAME": "web", "SERVER_PORT": "8080"},
        },
        "user": {"id": "7", "email": "ana@example.com"},
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": f"token {AGENT_TOKEN} is invalid",
                    "stacktrace": {"frames": [{"function": "view", "context_line": "x = 1"}]},
                }
            ]
        },
        "breadcrumbs": {
            "values": [
                {"category": "httplib", "message": "Authorization: Bearer abc.def.ghi"},
                {"category": "query", "message": "select 1"},
            ]
        },
        "extra": {"args": [f"{OAUTH_ACCESS_SCHEME}{SECRET_PART}"]},
    }
    event.update(overrides)
    return event


def scrub(event: dict[str, Any]) -> dict[str, Any] | None:
    """before_send on a plain dict, which is what the SDK hands it at runtime."""
    return cast("dict[str, Any] | None", before_send(cast("Event", event), {}))


@pytest.mark.unit
class TestBeforeSend:
    def test_keeps_only_the_allowlisted_headers(self) -> None:
        event = scrub(an_event())

        assert event is not None
        assert event["request"]["headers"] == {
            "Host": "symban.app",
            "User-Agent": "Mozilla/5.0",
            "Accept": "text/html",
            "Content-Type": "application/x-www-form-urlencoded",
            "Content-Length": "42",
        }

    def test_allowlist_ignores_header_case(self) -> None:
        event = scrub(an_event(request={"headers": {"host": "symban.app", "authorization": "x"}}))

        assert event is not None
        assert event["request"]["headers"] == {"host": "symban.app"}

    def test_drops_body_cookies_and_query_string(self) -> None:
        event = scrub(an_event())

        assert event is not None
        assert {"data", "cookies", "query_string"} & event["request"].keys() == set()
        assert event["request"]["method"] == "POST"
        assert event["request"]["env"] == {"SERVER_NAME": "web", "SERVER_PORT": "8080"}

    def test_replaces_the_reset_token_in_the_url_and_transaction(self) -> None:
        event = scrub(an_event(transaction="/password-reset/MQ/cx1a2b-0123456789abcdef/"))

        assert event is not None
        assert event["request"]["url"] == "https://symban.app/password-reset/<uidb64>/<token>/"
        assert event["transaction"] == "/password-reset/<uidb64>/<token>/"

    @pytest.mark.parametrize(
        "path", ["/password-reset/", "/password-reset/sent/", "/password-reset/done/"]
    )
    def test_leaves_the_other_reset_pages_alone(self, path: str) -> None:
        event = scrub(an_event(request={"url": f"https://symban.app{path}"}))

        assert event is not None
        assert event["request"]["url"] == f"https://symban.app{path}"

    def test_replaces_the_invitation_token_in_the_url_transaction_and_any_string(self) -> None:
        # The emailed invite link (K141.3): its first visit carries the token.
        link = "/invite/lFRhLxN8khdIy0Fu9pd9S0S1_C3k8dugHWAyQoSXoEA/"  # pragma: allowlist secret
        event = scrub(
            an_event(transaction=link, request={"url": f"https://symban.app{link}"})
            | {"message": f"Not Found: {link}"}
        )

        assert event is not None
        assert event["request"]["url"] == "https://symban.app/invite/<token>/"
        assert event["transaction"] == "/invite/<token>/"
        assert event["message"] == "Not Found: /invite/<token>/"

    def test_replaces_the_upload_link_token_everywhere(self) -> None:
        # K434: a 500 in the upload rolls the link's spend back, so the token
        # in the URL is still good for up to 10 minutes.
        token = "0KxxC_v_QRwLOkJUURy15t0e9SKq6-B3U0EJEjkTWAE"  # pragma: allowlist secret
        link = f"/upload/{token}"
        event = scrub(
            an_event(transaction=link, request={"url": f"https://symban.app{link}"})
            | {
                "message": f"Internal Server Error: {link}",
                "tags": {"url": f"https://symban.app{link}?x=1"},
                "breadcrumbs": {"values": [{"category": "django", "message": f"POST {link}"}]},
            }
        )

        assert event is not None
        assert event["request"]["url"] == "https://symban.app/upload/<token>"
        assert event["transaction"] == "/upload/<token>"
        assert event["message"] == "Internal Server Error: /upload/<token>"
        assert event["tags"] == {"url": "https://symban.app/upload/<token>?x=1"}
        assert event["breadcrumbs"]["values"][0]["message"] == "POST /upload/<token>"
        assert token not in str(event)

    @pytest.mark.parametrize(
        "path",
        [
            "/signup/",
            "/signup/sent/",
            "/signup/finish/",
            "/settings/account/email/confirm/",
            "/b/7/version/",
        ],
    )
    def test_leaves_the_pages_without_a_secret_alone(self, path: str) -> None:
        event = scrub(an_event(request={"url": f"https://symban.app{path}"}))

        assert event is not None
        assert event["request"]["url"] == f"https://symban.app{path}"

    def test_keeps_the_board_of_a_watch_url(self) -> None:
        event = scrub(an_event(request={"url": f"https://symban.app/b/7/version/{SECRET_PART}"}))

        assert event is not None
        assert event["request"]["url"] == "https://symban.app/b/7/version/<watch_key>"

    @pytest.mark.parametrize("path", ["/invite/accept/", "/invite/accept/switch/"])
    def test_leaves_the_accept_pages_alone(self, path: str) -> None:
        event = scrub(an_event(request={"url": f"https://symban.app{path}"}))

        assert event is not None
        assert event["request"]["url"] == f"https://symban.app{path}"

    def test_does_not_send_the_user(self) -> None:
        event = scrub(an_event())

        assert event is not None
        assert "user" not in event

    def test_filters_tokens_in_the_exception_breadcrumbs_and_extra(self) -> None:
        event = scrub(an_event())

        assert event is not None
        [exception] = event["exception"]["values"]
        assert exception["value"] == "token [Filtered] is invalid"
        assert event["breadcrumbs"]["values"][0]["message"] == "Authorization: Bearer [Filtered]"
        assert event["breadcrumbs"]["values"][1]["message"] == "select 1"
        assert event["extra"] == {"args": ["[Filtered]"]}
        assert SECRET_PART not in repr(event)

    @pytest.mark.parametrize(
        "scheme",
        [
            TOKEN_SCHEME,
            OAUTH_ACCESS_SCHEME,
            OAUTH_REFRESH_SCHEME,
            SECRET_SCHEME,
            INTEGRATION_SECRET_SCHEME,
            # kanban.ia's schemes before K116.2, still worth catching in a log line.
            "kia_",
            "kiao_",
        ],
    )
    def test_filters_every_token_scheme(self, scheme: str) -> None:
        event = scrub({"message": f"got {scheme}{SECRET_PART}."})

        assert event == {"message": "got [Filtered]."}

    def test_filters_an_email_integrations_address(self) -> None:
        # K136: the token in `<slug>-<token>@in.symban.app` is a credential.
        event = scrub({"message": f"mail for Alerts-K7m2q9xd4r@{INBOUND_EMAIL_DOMAIN}, ok"})

        assert event == {"message": "mail for [Filtered], ok"}

    def test_keeps_other_addresses(self) -> None:
        event = scrub({"message": "mail for ana@example.com"})

        assert event == {"message": "mail for ana@example.com"}

    def test_a_long_run_of_address_characters_takes_linear_time(self) -> None:
        # K441: the address regex rescanned a run from each of its characters,
        # 1 s on 20k. Linear takes about a millisecond; the bound leaves slack.
        text = "a" * 20_000 + f" and b.c@{INBOUND_EMAIL_DOMAIN}"
        start = time.perf_counter()

        event = scrub({"message": text})

        assert time.perf_counter() - start < 0.25
        assert event == {"message": "a" * 20_000 + " and [Filtered]"}

    @pytest.mark.parametrize("glue", ["-", ".", "+", "%"])
    def test_filters_an_address_glued_to_the_one_before(self, glue: str) -> None:
        # K441 review round 1: a run-start lookbehind alone refused the second
        # address, since the glue is an address character too, and its token
        # reached Sentry.
        address = f"a@{INBOUND_EMAIL_DOMAIN}"

        event = scrub({"message": f"{address}{glue}b@{INBOUND_EMAIL_DOMAIN}"})

        assert event == {"message": "[Filtered][Filtered]"}

    def test_filters_what_the_quadratic_address_regex_filtered(self) -> None:
        # K441: the linear regex must match exactly where the original one
        # (below) did. Seeded strings built from the pieces that decide a
        # match: addresses, address characters as glue, "@", the domain and its parts.
        original = re.compile(
            rf"[A-Za-z0-9._%+-]+@{re.escape(INBOUND_EMAIL_DOMAIN)}\b", re.IGNORECASE
        )
        domain = INBOUND_EMAIL_DOMAIN
        pieces = ["a", "Z", "-", ".", "+", "%", "_", "@", " ", ",", "é", f"a@{domain}",
                  f"@{domain}", f"b@{domain.upper()}", domain, "in.", ".app", "apps"]  # fmt: skip
        rng = random.Random(441)
        for _ in range(5_000):
            text = "".join(rng.choice(pieces) for _ in range(rng.randint(1, 12)))

            assert _INBOUND_ADDRESS.sub("#", text) == original.sub("#", text), text

    def test_keeps_a_bare_scheme_in_source_code(self) -> None:
        # Frames' context lines show the source, e.g. TOKEN_SCHEME = "sym_".
        event = scrub({"message": f'TOKEN_SCHEME = "{TOKEN_SCHEME}"'})

        assert event == {"message": f'TOKEN_SCHEME = "{TOKEN_SCHEME}"'}

    def test_replaces_the_reset_token_in_any_string(self) -> None:
        # e.g. a log line or an exception message quoting the emailed link.
        event = scrub(
            {
                "message": "Not Found: /password-reset/MQ/cx1a2b-0123456789abcdef/ (see /password-reset/ x/y/)"
            }
        )

        assert event == {
            "message": "Not Found: /password-reset/<uidb64>/<token>/ (see /password-reset/ x/y/)"
        }

    def test_keeps_only_scheme_and_host_of_outgoing_http_breadcrumbs(self) -> None:
        # Webhook URLs are the agents': path and query may carry their keys.
        event = scrub(
            {
                "breadcrumbs": {
                    "values": [
                        {
                            "category": "httplib",
                            "type": "http",
                            "data": {
                                "url": "https://agent.example.com:8443/hook/SECRETPATH",
                                "http.method": "POST",
                                "http.query": "key=s3cr3tq",
                                "http.fragment": "frag",
                                "status_code": 500,
                            },
                        }
                    ]
                }
            }
        )

        assert event == {
            "breadcrumbs": {
                "values": [
                    {
                        "category": "httplib",
                        "type": "http",
                        "data": {
                            "url": "https://agent.example.com:8443",
                            "http.method": "POST",
                            "status_code": 500,
                        },
                    }
                ]
            }
        }

    def test_handles_a_worker_event_without_a_request(self) -> None:
        event = scrub({"message": "boom", "tags": {"job": "apps.x.worker.y"}})

        assert event == {"message": "boom", "tags": {"job": "apps.x.worker.y"}}


# --- Every route with a secret in its path is scrubbed (K435) ---------------

# A URL kwarg carries a credential when its name is, or ends in, `token`,
# `secret` or `key` (`token`, `watch_key`, `client_secret`).
_SECRET_KWARG = re.compile(r"(?:^|_)(?:token|secret|key)$")
# Routes the rule flags whose kwarg is not a credential, with the reason.
_NOT_A_SECRET = {
    "b/<int:board_id>/settings/fields/<str:key>/": "a card field's key, named by the board's people",
}
# `<name>` and `<converter:name>` in a path() route; `(?P<name>` in a re_path().
_KWARG = re.compile(r"<(?:\w+:)?(\w+)>")


def _routes(patterns: list[Any], prefix: str = "") -> Iterator[str]:
    """Every route of the URLconf, includes flattened, as `str(pattern)` reads."""
    for entry in patterns:
        route = prefix + str(entry.pattern)
        if isinstance(entry, URLResolver):
            yield from _routes(entry.url_patterns, route)
        else:
            yield route


def _secret_routes() -> dict[str, list[str]]:
    routes = {}
    for route in _routes(get_resolver().url_patterns):
        secrets = [name for name in _KWARG.findall(route) if _SECRET_KWARG.search(name)]
        if secrets and route not in _NOT_A_SECRET:
            routes[route] = secrets
    return routes


def _sample_path(route: str, secrets: list[str]) -> str:
    """The route with the made-up secret in each secret kwarg and `7` in the
    others (an int, a slugged id, a uidb64 and a str all accept it)."""
    return "/" + _KWARG.sub(lambda match: SECRET_PART if match[1] in secrets else "7", route)


@pytest.mark.integration
class TestEveryTokenRouteIsScrubbed:
    """The gate that keeps a route's secret out of Sentry (K435).

    It walks the URLconf and takes every route with a kwarg named, or ending
    in, `token`, `secret` or `key` (rule in _SECRET_KWARG). For each it builds
    the URL with a made-up secret and requires before_send to leave no trace
    of it in the request URL, the transaction or a log line. A new route that
    carries a token fails here until core/observability.py scrubs it, so the
    scrub never depends on someone remembering (K434's /upload/<token> did
    not). A flagged kwarg that is not a credential goes in _NOT_A_SECRET,
    with the reason.
    """

    def test_finds_the_known_token_routes(self) -> None:
        # Without this, a walk that found nothing would pass the gate below.
        assert {
            "password-reset/<uidb64>/<token>/",
            "invite/<str:token>/",
            "upload/<str:token>",
        } <= set(_secret_routes())

    def test_every_secret_in_a_path_is_scrubbed(self) -> None:
        leaks = []
        for route, secrets in _secret_routes().items():
            path = _sample_path(route, secrets)
            assert resolve(path).route == route, f"the sample {path} does not resolve to {route}"
            event = scrub(
                an_event(transaction=path, request={"url": f"https://symban.app{path}"})
                | {"message": f"Internal Server Error: {path}"}
            )
            if SECRET_PART in str(event):
                leaks.append(
                    f"{route}: its {', '.join(secrets)} reaches Sentry. Add its pattern to"
                    " _PATH_SECRETS in core/observability.py, or, if it is not a credential,"
                    " add the route to _NOT_A_SECRET in this file with the reason."
                )
        assert not leaks, "\n".join(leaks)


# --- Capture, end to end through the real SDK, never over the network -------


@login_not_required
@csrf_exempt  # the POST must reach the view to crash, as a form's would
def _crashing_view(request: HttpRequest) -> HttpResponse:
    raise RuntimeError(f"boom with {AGENT_TOKEN}")


@login_not_required
def _forbidden_view(request: HttpRequest) -> HttpResponse:
    raise PermissionDenied


@login_not_required
@csrf_protect
def _form_view(request: HttpRequest) -> HttpResponse:
    return HttpResponse("ok")


urlpatterns = [
    path("crash/", _crashing_view),
    path("forbidden/", _forbidden_view),
    path("form/", _form_view),
    # The error pages (K214) link to the app's pages, as in config.urls.
    path("", include(("core.urls", "core"), namespace="core")),
]
handler400 = "core.views.bad_request_view"


@pytest.fixture
def sentry_events() -> Iterator[Callable[[], list[dict[str, Any]]]]:
    """Production's init_sentry with a fake DSN and transport; off again after."""
    with recording_sentry() as events:
        yield events


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
@pytest.mark.urls(__name__)
class TestWebCapture:
    @pytest.fixture(autouse=True)
    def _testserver_allowed(self, settings: Any) -> None:
        settings.ALLOWED_HOSTS = ["testserver"]

    def test_a_500_sends_exactly_one_event_without_secrets(
        self, sentry_events: Callable[[], list[dict[str, Any]]]
    ) -> None:
        # Django also logs the 500 on django.request with exc_info; the
        # Django integration ignores that logger, so no second event.
        status = asgi_request(
            "POST",
            "/crash/?code=oauth-code&next=/boards/1/",
            body=b"password=hunter2",  # pragma: allowlist secret
            content_type="application/x-www-form-urlencoded",
            authorization=f"Bearer {AGENT_TOKEN}",
            cookie="sessionid=s3ss10n",
            x_csrftoken="csrf-t0ken",
            user_agent="pytest",
        )

        assert status == 500
        [event] = sentry_events()
        assert (event["release"], event["environment"], event["tags"]["service"]) == (
            "0123abc",
            "production",
            "web",
        )
        assert event["transaction"] == "/crash/"
        [exception] = event["exception"]["values"]
        assert exception["type"] == "RuntimeError"
        assert exception["value"] == "boom with [Filtered]"
        assert exception["stacktrace"]["frames"][-1]["function"] == "_crashing_view"
        assert event["request"]["url"] == "http://testserver/crash/"
        assert event["request"]["method"] == "POST"
        assert event["request"]["headers"] == {
            "host": "testserver",
            "content-type": "application/x-www-form-urlencoded",
            "user-agent": "pytest",
        }
        assert {"data", "cookies", "query_string"} & event["request"].keys() == set()
        assert "user" not in event
        for secret in (SECRET_PART, "hunter2", "s3ss10n", "oauth-code", "csrf-t0ken"):
            assert secret not in repr(event)

    def test_a_404_sends_nothing(self, sentry_events: Callable[[], list[dict[str, Any]]]) -> None:
        assert asgi_request("GET", "/nowhere/") == 404
        assert sentry_events() == []

    def test_a_403_sends_nothing(self, sentry_events: Callable[[], list[dict[str, Any]]]) -> None:
        assert asgi_request("GET", "/forbidden/") == 403
        assert sentry_events() == []

    def test_a_csrf_failure_sends_nothing(
        self, sentry_events: Callable[[], list[dict[str, Any]]]
    ) -> None:
        assert asgi_request("POST", "/form/") == 403
        assert sentry_events() == []

    def test_a_disallowed_host_sends_nothing(
        self, sentry_events: Callable[[], list[dict[str, Any]]]
    ) -> None:
        # Django logs it at ERROR on django.security.DisallowedHost, which the
        # logging integration would turn into an event: init_sentry ignores it.
        assert asgi_request("GET", "/form/", host="evil.example") == 400
        assert sentry_events() == []


@pytest.mark.integration
class TestInitSentry:
    def test_sends_no_pii_no_locals_no_body_and_no_traces(
        self, sentry_events: Callable[[], list[dict[str, Any]]]
    ) -> None:
        options = sentry_sdk.get_client().options

        assert {
            key: options[key]
            for key in (
                "send_default_pii",
                "include_local_variables",
                "max_request_body_size",
                "traces_sample_rate",
                "before_send",
            )
        } == {
            "send_default_pii": False,
            "include_local_variables": False,
            "max_request_body_size": "never",
            "traces_sample_rate": None,
            "before_send": before_send,
        }


@pytest.mark.integration
class TestInitSentryWithABadDsn:
    @pytest.mark.parametrize(
        "dsn",
        [
            pytest.param("not-a-dsn", id="no-scheme"),
            pytest.param("https://sentry.invalid/1", id="no-public-key"),
        ],
    )
    def test_warns_without_the_dsn_and_leaves_reporting_off(
        self, dsn: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # A typo in an optional variable must not stop the web or the worker
        # from booting (prod.py calls this at import time).
        init_sentry(dsn=dsn, release="0123abc", environment="production", service="web")

        assert sentry_sdk.get_client().is_active() is False
        err = capsys.readouterr().err
        assert "SENTRY_DSN is not a valid DSN; error reporting is off." in err
        assert dsn not in err


class _HeaderRecorder(BaseHTTPRequestHandler):
    seen: ClassVar[list[dict[str, str]]] = []

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        _HeaderRecorder.seen.append({name.lower(): value for name, value in self.headers.items()})
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        pass  # keep the test output clean


@pytest.fixture
def agent_endpoint() -> Iterator[str]:
    """A local stand-in for an agent's webhook receiver."""
    _HeaderRecorder.seen = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _HeaderRecorder)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _post_to_agent(url: str) -> None:
    webhook_gateway.post(url, "127.0.0.1", b"{}", {"Content-Type": "application/json"})


@pytest.mark.integration
class TestOutgoingWebhooks:
    def test_carry_no_sentry_trace_headers(
        self, sentry_events: Callable[[], list[dict[str, Any]]], agent_endpoint: str
    ) -> None:
        # `baggage` would tell a third party our release SHA and environment.
        _post_to_agent(f"{agent_endpoint}/hook/")

        [headers] = _HeaderRecorder.seen
        assert {"sentry-trace", "baggage", "traceparent"} & headers.keys() == set()

    def test_leave_no_path_or_query_in_a_failure_event(
        self, sentry_events: Callable[[], list[dict[str, Any]]], agent_endpoint: str
    ) -> None:
        @report_job_failure
        def deliver_then_fail() -> None:
            _post_to_agent(f"{agent_endpoint}/hook/SECRETPATH?key=s3cr3tq#frag")
            raise ValueError("after the delivery")

        with pytest.raises(ValueError):
            deliver_then_fail()

        [event] = sentry_events()
        [crumb] = [c for c in event["breadcrumbs"]["values"] if c.get("category") == "httplib"]
        assert crumb["data"]["url"] == agent_endpoint
        # Not repr(event): the frames' source context shows this test's own URL.
        for secret in ("SECRETPATH", "s3cr3tq", "frag"):
            assert secret not in repr(event["breadcrumbs"])


@report_job_failure
def _failing_job(dispatch_id: str) -> None:
    raise ValueError("delivery broke")


@report_job_failure
def _timed_out_job() -> None:
    raise TimeoutException


@report_job_failure
def _fine_job(value: int) -> int:
    return value * 2


@pytest.mark.integration
class TestReportJobFailure:
    def test_a_failing_job_sends_one_event_and_still_fails(
        self, sentry_events: Callable[[], list[dict[str, Any]]]
    ) -> None:
        with pytest.raises(ValueError, match="delivery broke"):
            _failing_job("9f1c")

        [event] = sentry_events()
        assert event["tags"]["job"] == f"{__name__}._failing_job"
        assert event["tags"]["service"] == "web"
        assert event["contexts"]["job"] == {"args": ["9f1c"], "kwargs": {}}
        assert event["exception"]["values"][0]["value"] == "delivery broke"

    def test_a_timed_out_job_is_reported_too(
        self, sentry_events: Callable[[], list[dict[str, Any]]]
    ) -> None:
        # django-q's TimeoutException is a SystemExit, not an Exception.
        with pytest.raises(TimeoutException):
            _timed_out_job()

        [event] = sentry_events()
        assert event["exception"]["values"][0]["type"] == "TimeoutException"

    def test_a_job_that_works_returns_its_result_and_sends_nothing(
        self, sentry_events: Callable[[], list[dict[str, Any]]]
    ) -> None:
        assert _fine_job(21) == 42
        assert sentry_events() == []

    def test_the_job_tag_does_not_leak_to_later_events(
        self, sentry_events: Callable[[], list[dict[str, Any]]]
    ) -> None:
        with pytest.raises(ValueError):
            _failing_job("9f1c")
        sentry_sdk.capture_message("later")

        later = sentry_events()[1]
        assert "job" not in later.get("tags", {})

    def test_smoke_failure_is_a_reported_job_that_raises(
        self, sentry_events: Callable[[], list[dict[str, Any]]]
    ) -> None:
        with pytest.raises(RuntimeError, match="K128 smoke"):
            smoke_failure()

        [event] = sentry_events()
        assert event["tags"]["job"] == "core.observability.smoke_failure"

    def test_a_job_sees_no_breadcrumbs_of_the_jobs_before_it(
        self, sentry_events: Callable[[], list[dict[str, Any]]]
    ) -> None:
        # One worker process runs jobs of every workspace one after another.
        @report_job_failure
        def earlier_job() -> None:
            sentry_sdk.add_breadcrumb(category="test", message="earlier job was here")

        earlier_job()
        with pytest.raises(ValueError):
            _failing_job("9f1c")

        [event] = sentry_events()
        assert "earlier job was here" not in repr(event)

    def test_the_django_q_failure_log_adds_no_second_event(
        self, sentry_events: Callable[[], list[dict[str, Any]]]
    ) -> None:
        # django-q's monitor logs each failure at ERROR under a unique task
        # name; report_job_failure already sent it, so the log line is ignored.
        logging.getLogger("django-q").error("Failed [lima-bravo-nine-six] - boom")

        assert sentry_events() == []

    def test_without_sentry_a_failing_job_just_fails(self) -> None:
        with pytest.raises(ValueError, match="delivery broke"):
            _failing_job("9f1c")


def _worker_jobs() -> list[tuple[str, Callable[..., Any]]]:
    apps_dir = Path(__file__).resolve().parents[1] / "apps"
    jobs: list[tuple[str, Callable[..., Any]]] = []
    for worker in sorted(apps_dir.glob("*/worker.py")):
        module = importlib.import_module(f"apps.{worker.parent.name}.worker")
        jobs += [
            (f"{module.__name__}.{name}", function)
            for name, function in inspect.getmembers(module, inspect.isfunction)
            if function.__module__ == module.__name__ and not name.startswith("_")
        ]
    return jobs


@pytest.mark.unit
def test_every_worker_job_reports_its_failures() -> None:
    # Gate (K128 D6): a new job in apps/*/worker.py without
    # @report_job_failure fails here, so no job can fail silently.
    jobs = _worker_jobs()

    assert {name for name, _ in jobs} >= {
        "apps.accounts.worker.send_reset_email",
        "apps.accounts.worker.purge_reset_emails",
        "apps.dispatches.worker.deliver_webhook",
        "apps.integrations.worker.apply_delivery",
        "apps.integrations.worker.sweep_deliveries",
        "apps.oauth.worker.sweep",
    }
    assert [name for name, function in jobs if not reports_job_failures(function)] == []


@pytest.mark.unit
def test_the_gate_tells_a_reported_job_from_a_plain_function() -> None:
    def plain() -> None: ...

    assert reports_job_failures(_fine_job) is True
    assert reports_job_failures(plain) is False

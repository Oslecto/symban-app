"""Error reporting to Sentry (K128). Technical, no business rules.

On only in production with SENTRY_DSN (config/settings/prod.py calls
init_sentry); dev and tests never initialize the SDK, so every capture call
below is a no-op there.
"""

import functools
import re
import sys
from collections.abc import Callable
from typing import Any, cast

import sentry_sdk
from django_q.exceptions import TimeoutException
from sentry_sdk.integrations.logging import ignore_logger
from sentry_sdk.transport import Transport
from sentry_sdk.types import Event, Hint
from sentry_sdk.utils import BadDsn

FILTERED = "[Filtered]"

# Allowlist, not denylist: a header added tomorrow (a proxy's, a client's
# credential) stays out until someone decides it is safe.
_KEPT_HEADERS = frozenset({"host", "user-agent", "accept", "content-type", "content-length"})
# Body (passwords, OAuth client secrets and codes, /mcp JSON-RPC), cookies
# (session) and query string (OAuth code/state, next).
_DROPPED_REQUEST_KEYS = ("data", "cookies", "query_string")

# The routes that carry a secret in their path, each replaced by its pattern
# wherever it shows (request URL, transaction, a log line). The gate in
# test_observability walks the URLconf and fails for a route with a token,
# key or secret kwarg missing here (K435). A secret segment ends at a slash,
# whitespace, a query string, a fragment or a quote, so what follows stays.
_SEGMENT = r"[^/\s?#\"']+"
_PATH_SECRETS = (
    # The emailed reset link (apps/accounts, password_reset_confirm).
    # Exactly two segments, so /password-reset/sent/ and /done/ stay.
    (re.compile(r"/password-reset/[^/\s]+/[^/\s]+/"), "/password-reset/<uidb64>/<token>/"),
    # The emailed invite link (apps/workspaces, accept_invitation): its first
    # visit carries the token, then the page moves it to the session and
    # redirects to /invite/accept/, which stays.
    (re.compile(r"/invite/(?!accept/)[^/\s]+/"), "/invite/<token>/"),
    # An upload link (apps/tasks, upload, K434): the token is the only
    # authorization of the upload, and a request that fails with a 500 leaves
    # the link unspent, still good for minutes.
    (re.compile(rf"/upload/{_SEGMENT}"), "/upload/<token>"),
    # The emailed signup link (apps/workspaces, signup_link); /signup/sent/
    # and /signup/finish/ stay.
    (re.compile(rf"/signup/(?!(?:sent|finish)/){_SEGMENT}"), "/signup/<token>"),
    # The emailed link that confirms a new address (apps/accounts,
    # email_change_link).
    (
        re.compile(rf"/settings/account/email/confirm/{_SEGMENT}"),
        "/settings/account/email/confirm/<token>",
    ),
    # The unsubscribe link of an email and its undo (apps/lifecycle).
    (re.compile(rf"/email/unsubscribe/{_SEGMENT}"), "/email/unsubscribe/<token>"),
    # A board's watch URL (apps/tasks, watch_version): the key alone lets
    # anyone read the board's version.
    (re.compile(rf"(/b/[^/\s]+/version/){_SEGMENT}"), r"\1<watch_key>"),
)

# Schemes of the raw secrets this app issues: agent/workspace tokens `sym_`,
# OAuth `symo_`/`symr_` (apps/agents/domain/tokens.py), webhook signing
# secrets `whsec_` (apps/agents/domain/webhooks.py), integration secrets and
# tokens `symh_` (apps/integrations/domain/verification.py), and kanban.ia's `kia_`/
# `kiao_` from before K116.2. Repeated here, not imported, so the settings
# module that calls init_sentry loads no app code; test_observability pins
# the list to the domain constants. A bare scheme (source code showing
# TOKEN_SCHEME = "sym_") is not a secret and stays.
_TOKEN = re.compile(r"\b(?:symo|symr|symh|sym|whsec|kiao|kia)_[A-Za-z0-9_-]+")
_BEARER = re.compile(r"\b(Bearer)\s+\S+", re.IGNORECASE)
# An email integration's address (K136): its token is the credential. The
# domain repeats apps/integrations/domain/email.py's EMAIL_DOMAIN (pinned by
# test_observability), for the reason above. A match starts only where a
# run of address characters starts, or right after an address (the next one
# may be glued to it by "-", ".", "+" or "%"): starting anywhere, sub()
# scanned a long run again from each of its characters (1 s on 20k, K441).
_INBOUND_ADDRESS = re.compile(
    r"(?:(?<![A-Za-z0-9._%+-])|(?<=@in\.symban\.app))[A-Za-z0-9._%+-]+@in\.symban\.app\b",
    re.IGNORECASE,
)


# Outgoing HTTP breadcrumbs (httplib: the webhooks to agents) keep only the
# scheme and host; path, query and fragment may carry an agent's key.
# redos: allow `.*$` under DOTALL takes the rest at once and nothing after it can fail.
_OUTGOING_URL = re.compile(r"^([a-z][a-z0-9+.-]*://[^/?#]*).*$", re.IGNORECASE | re.DOTALL)
_DROPPED_BREADCRUMB_DATA = ("http.query", "http.fragment")


def _scrub_string(value: str) -> str:
    for link, pattern in _PATH_SECRETS:
        value = link.sub(pattern, value)
    value = _INBOUND_ADDRESS.sub(FILTERED, value)
    return _BEARER.sub(rf"\1 {FILTERED}", _TOKEN.sub(FILTERED, value))


def _scrub(value: Any) -> Any:
    """Every string anywhere in the event, recursively.

    Any: an event is arbitrary JSON (dicts, lists, strings, numbers).
    """
    if isinstance(value, str):
        return _scrub_string(value)
    if isinstance(value, dict):
        return {key: _scrub(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    return value


def _scrub_request(request: dict[str, Any]) -> dict[str, Any]:
    kept = {key: value for key, value in request.items() if key not in _DROPPED_REQUEST_KEYS}
    if "headers" in kept:
        kept["headers"] = {
            name: value for name, value in kept["headers"].items() if name.lower() in _KEPT_HEADERS
        }
    return kept


def _scrub_breadcrumb(crumb: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(crumb.get("data"), dict):
        return crumb
    data = {
        key: value for key, value in crumb["data"].items() if key not in _DROPPED_BREADCRUMB_DATA
    }
    if isinstance(data.get("url"), str):
        data["url"] = _OUTGOING_URL.sub(r"\1", data["url"])
    return {**crumb, "data": data}


def before_send(event: Event, hint: Hint) -> Event | None:
    """Strip what may identify a person or carry a secret, on top of
    send_default_pii=False (K128 D4). The event names the route and the
    release, not who hit it.
    """
    # Any: past the SDK's TypedDict an event is free-form JSON.
    data: dict[str, Any] = {key: value for key, value in event.items() if key != "user"}
    if "request" in data:
        data["request"] = _scrub_request(data["request"])
    if isinstance(data.get("breadcrumbs"), dict):
        crumbs = data["breadcrumbs"].get("values", [])
        data["breadcrumbs"] = {
            **data["breadcrumbs"],
            "values": [_scrub_breadcrumb(crumb) for crumb in crumbs],
        }
    return cast("Event", _scrub(data))


# The wrappers report_job_failure built, so the gate in test_observability
# can tell a reported job from a plain function.
_REPORTED_JOBS: set[Callable[..., Any]] = set()


def report_job_failure[**P, R](func: Callable[P, R]) -> Callable[P, R]:
    """Decorate every django-q job (K128 D6): send its failure to Sentry, then
    re-raise so the task is still recorded as failed (`manage.py failed_jobs`).

    django-q2 catches the exception in its child process and keeps only its
    text, and Sentry has no django-q integration: without this a failed job
    is never reported. TimeoutException is a SystemExit (django-q stops a
    job that runs past Q_CLUSTER timeout with it), so it is named apart.
    The flush is there because the child may be killed right after.
    """
    job = f"{func.__module__}.{func.__qualname__}"

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        # Its own isolation scope: a worker process runs jobs of every
        # workspace in turn, and one job's breadcrumbs (webhook calls) must
        # not end up in the next one's failure.
        with sentry_sdk.isolation_scope() as scope:
            try:
                return func(*args, **kwargs)
            except (Exception, TimeoutException) as error:
                scope.set_tag("job", job)
                # Job payloads carry ids, never objects (CLAUDE.md, "Idempotency").
                scope.set_context("job", {"args": list(args), "kwargs": kwargs})
                sentry_sdk.capture_exception(error)
                sentry_sdk.flush(timeout=2)
                raise

    _REPORTED_JOBS.add(wrapper)
    return wrapper


def reports_job_failures(func: Callable[..., Any]) -> bool:
    return func in _REPORTED_JOBS


def init_sentry(
    *,
    dsn: str,
    release: str | None,
    environment: str,
    service: str | None,
    transport: Transport | None = None,
) -> None:
    """Turn error reporting on for this process (web or worker).

    No traces_sample_rate: tracing stays off (APM is out of K128's scope).
    No local variables: names like `raw` hold a token in authenticate_token
    and no scrubber knows them. `transport` is for tests, which pass one that
    never touches the network.
    """
    try:
        sentry_sdk.init(
            dsn=dsn,
            release=release,
            environment=environment,
            send_default_pii=False,
            include_local_variables=False,
            max_request_body_size="never",
            # Even with tracing off the SDK adds sentry-trace and baggage
            # (release, environment) to outgoing requests: the webhooks go to
            # the agents' third-party endpoints.
            trace_propagation_targets=[],
            before_send=before_send,
            transport=transport,
        )
    except BadDsn:
        # Settings call this at boot: a mistyped optional variable must not
        # take down the web and the worker. The DSN itself is not echoed.
        print("SENTRY_DSN is not a valid DSN; error reporting is off.", file=sys.stderr)
        return
    if service:
        sentry_sdk.get_global_scope().set_tag("service", service)
    # Each "Failed <task>" line of the django-q monitor would be one more
    # event, with a unique task name, for a failure report_job_failure sent.
    ignore_logger("django-q")
    # A request with a Host outside ALLOWED_HOSTS is noise (scanners), but
    # Django logs it at ERROR, which the logging integration would send.
    ignore_logger("django.security.DisallowedHost")


@report_job_failure
def smoke_failure() -> None:
    """A job that only fails: `async_task("core.observability.smoke_failure")`
    proves, after a deploy, that worker failures reach Sentry (K128 D8)."""
    raise RuntimeError("K128 smoke")

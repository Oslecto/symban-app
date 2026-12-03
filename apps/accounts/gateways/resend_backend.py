"""Django email backend over Resend's HTTPS API (K127). It replaces the SMTP
relay, whose port the host's outbound network did not reach (a timeout in
socket.connect, before TLS). A class, not functions: it is Django's
backend contract, so MAILERS, the console in dev and locmem in the tests
keep working unchanged.

Standard library only: one POST with a timeout needs no client dependency
(CLAUDE.md, "Dependencies"; same as apps/dispatches/gateways/webhook_gateway).

A failure keeps an allowlist and nothing else: the HTTP status, whether the
body was JSON, a provider category (`name`) matching ``^[a-z][a-z0-9_]{1,64}$``,
and an ``x-request-id`` matching ``^[A-Za-z0-9_-]{1,64}$``. The body, the
reason phrase, every other header, the API key, the recipient and Resend's
``message`` (it can echo the recipient) are dropped. The urllib error is not
chained: its text is that reason phrase, and the object keeps the headers
and the body.

A 200 counts as acceptance only when its JSON object has an ``id`` of that
same token shape. Anything else is a transient failure, so a later manual
run is still one email under the idempotency key, and it is never success.

Every request names the product (``USER_AGENT``). Cloudflare in front of
the API refuses urllib's default ``Python-urllib/<version>`` with a plain-text
403 ``error code: 1010`` before the request reaches Resend (production, K122).
A browser identity would impersonate one. That page, served with
``server: cloudflare``, is the one non-JSON body given a name
(``cloudflare_1010``); the text itself is still dropped.
"""

import json
import logging
import re
import urllib.error
import urllib.request
from collections.abc import Sequence
from http.client import HTTPException
from typing import Any, NoReturn

from django.core.mail import EmailMessage, EmailMultiAlternatives
from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)

API_URL = "https://api.resend.com/emails"
TIMEOUT_SECONDS = 10
USER_AGENT = "Symban/1.0 (+https://symban.app)"
# Enough for a Resend error document. The bytes are parsed and discarded.
_MAX_BODY = 8192
# Resend's documented categories are snake_case (`validation_error`,
# `restricted_api_key`). Anything else, including a sentence or a bare 1010,
# is not a category and is not kept.
_CATEGORY = re.compile(r"^[a-z][a-z0-9_]{1,64}$")
# Cloudflare's "browser signature banned" page, plain text (K122).
_CLOUDFLARE_1010 = re.compile(rb"\berror code: 1010\b")
# Email ids and x-request-id. No '@', spaces, slashes or quotes, and bounded.
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# The caller sets it as an email header (the name Resend reads over SMTP);
# this backend sends it as the API's Idempotency-Key header instead.
IDEMPOTENCY_HEADER = "Resend-Idempotency-Key"
# Resend answers it only when the key's email was already accepted with a
# different payload (a resent reset email carries a new token): already sent.
ALREADY_SENT = (409, "invalid_idempotent_request")
TRANSIENT_CONFLICT = (409, "concurrent_idempotent_requests")


class ResendError(Exception):
    """Resend did not take the email. `transient`: a failure worth retrying
    (unreachable, timeout, 5xx, rate limit, the same key still in flight, a
    200 that was not a readable acceptance); otherwise Resend refused it and
    a retry would be refused again."""

    def __init__(
        self,
        status: int | None,
        name: str,
        transient: bool,
        *,
        body_kind: str = "",
        request_id: str = "",
    ) -> None:
        super().__init__(_message(status, name, body_kind, request_id))
        self.status = status
        self.name = name
        self.transient = transient
        self.body_kind = body_kind
        self.request_id = request_id


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the API key and the body somewhere else, so it
    surfaces as its 3xx status instead."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def _message(status: int | None, name: str, body_kind: str, request_id: str) -> str:
    if status is None:
        return f"Resend could not be reached: {name}"
    parts = [f"Resend answered {status}"]
    if body_kind:
        parts.append(body_kind)
    if name:
        parts.append(name)
    if request_id:
        parts.append(f"request_id={request_id}")
    return " ".join(parts)


def _is_transient(status: int, name: str) -> bool:
    return status >= 500 or status == 429 or (status, name) == TRANSIENT_CONFLICT


def _classify(raw: bytes) -> tuple[str, str]:
    """`(json|non_json, category)`. The category is empty when the body is
    not a JSON object or its `name` is not a bounded provider category."""
    try:
        parsed = json.loads(raw)
    except ValueError:
        return "non_json", ""
    if not isinstance(parsed, dict):
        return "json", ""
    name = parsed.get("name")
    if isinstance(name, str) and _CATEGORY.fullmatch(name):
        return "json", name
    return "json", ""


def _header(headers: object, name: str) -> str:
    getter = getattr(headers, "get", None)
    value = getter(name) if callable(getter) else None
    return value if isinstance(value, str) else ""


def _from_cloudflare(headers: object) -> bool:
    return _header(headers, "server").strip().lower() == "cloudflare"


def _request_id(headers: object) -> str:
    value = _header(headers, "x-request-id")
    return value if _TOKEN.fullmatch(value) else ""


def _read(response: Any) -> bytes:
    # Any: urllib's HTTPResponse and HTTPError both implement read().
    try:
        chunk = response.read(_MAX_BODY)
    except OSError:
        return b""
    return chunk if isinstance(chunk, bytes) else b""


def _from_http(exc: urllib.error.HTTPError) -> ResendError:
    raw = _read(exc)
    kind, name = _classify(raw)
    if kind == "non_json" and _from_cloudflare(exc.headers) and _CLOUDFLARE_1010.search(raw):
        name = "cloudflare_1010"
    return ResendError(
        exc.code,
        name,
        _is_transient(exc.code, name),
        body_kind=kind,
        request_id=_request_id(exc.headers),
    )


def _unreachable(exc: Exception) -> ResendError:
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    name = "timeout" if isinstance(reason, TimeoutError) else "unreachable"
    return ResendError(None, name, transient=True)


def _fail(error: ResendError) -> NoReturn:
    logger.warning("%s", error)
    raise error


def _accepted_id(raw: bytes) -> str:
    try:
        parsed = json.loads(raw)
    except ValueError:
        _fail(ResendError(200, "malformed_response", True, body_kind="non_json"))
    sent_id = parsed.get("id") if isinstance(parsed, dict) else None
    if isinstance(sent_id, str) and _TOKEN.fullmatch(sent_id):
        return sent_id
    _fail(ResendError(200, "malformed_response", True, body_kind="json"))


def _payload(message: EmailMessage) -> dict[str, Any]:
    # Any: a JSON object whose values are strings or lists of strings.
    payload: dict[str, Any] = {
        "from": message.from_email,
        "to": list(message.to),
        "subject": message.subject,
        "text": message.body,
    }
    if isinstance(message, EmailMultiAlternatives):
        for content, mimetype in message.alternatives:
            if mimetype == "text/html":
                payload["html"] = content
    # The email's own headers (List-Unsubscribe, K322.3). The idempotency
    # key is not one: it goes as the request's Idempotency-Key. A message
    # with no other header (every transactional email) sends no field.
    extra = {k: v for k, v in message.extra_headers.items() if k != IDEMPOTENCY_HEADER}
    if extra:
        payload["headers"] = extra
    return payload


class EmailBackend(BaseEmailBackend):
    def __init__(
        self, *, api_key: str = "", timeout: float = TIMEOUT_SECONDS, **kwargs: Any
    ) -> None:
        # Any: Django's own options (alias), passed through to the base.
        super().__init__(**kwargs)
        self.api_key = api_key
        self.timeout = timeout

    def send_messages(self, email_messages: Sequence[EmailMessage]) -> int:
        """Send each message; raises ResendError on the first one Resend
        does not take."""
        for message in email_messages:
            self._send(message)
        return len(email_messages)

    def _send(self, message: EmailMessage) -> None:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        }
        key = message.extra_headers.get(IDEMPOTENCY_HEADER)
        if key:
            headers["Idempotency-Key"] = key
        request = urllib.request.Request(
            API_URL, data=json.dumps(_payload(message)).encode(), headers=headers, method="POST"
        )
        # Proxies from the environment are ignored: the key goes to Resend only.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects)
        try:
            with opener.open(request, timeout=self.timeout) as response:
                sent_id = _accepted_id(_read(response))
        except urllib.error.HTTPError as exc:
            failure = _from_http(exc)
            exc.close()
            if (exc.code, failure.name) == ALREADY_SENT:
                logger.info("Resend already accepted this email (idempotency key reused).")
                return
        except (OSError, HTTPException) as exc:
            # URLError, refused connections, TLS errors and timeouts are all
            # OSError; a malformed response is HTTPException. The exception's
            # own text is not kept.
            failure = _unreachable(exc)
        else:
            logger.info("Resend accepted email %s.", sent_id)
            return
        # Outside the except, so the urllib error is not the cause or the
        # context. Raising inside the except would chain it.
        _fail(failure)

"""Resend Inbound (K136): its configuration, two env variables of the web
and the worker service (config/settings/base.py), and the Receiving API the
worker reads an email by (K136.2). Without both variables, receiving email
is off: the endpoint takes nothing and `check --deploy` says so.

Standard library only, as apps/accounts/gateways/resend_backend.py: GET
with a timeout, the product's User-Agent (Cloudflare in front of Resend
refuses urllib's default, K122), no redirects and no proxies (the API key
goes to Resend only). A failure keeps the HTTP status and a bounded
category; nothing of the email (sender, subject, body, address) is logged.
"""

import json
import re
import urllib.error
import urllib.request
from http.client import HTTPException
from typing import Any
from urllib.parse import quote

from django.conf import settings

from apps.integrations.domain.email_content import (
    AttachmentLink,
    InboundEmail,
    parse_attachment_links,
    parse_inbound_email,
)
from apps.integrations.domain.exceptions import EmailUnreadable, InvalidInboundEmail

API_URL = "https://api.resend.com"
TIMEOUT_SECONDS = 10
USER_AGENT = "Symban/1.0 (+https://symban.app)"
# An email's JSON (its text and HTML parts, its headers): Resend inlines
# images as data URIs in `html`, so the cap is generous.
MAX_EMAIL_BYTES = 20 * 1024 * 1024
_MAX_ERROR_BODY = 8192
_CATEGORY = re.compile(r"^[a-z][a-z0-9_]{1,64}$")
# Resend's ids (UUIDs): nothing that could change the path.
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MAX_ATTACHMENT_LINKS = 100


def is_configured() -> bool:
    return bool(settings.RESEND_INBOUND_API_KEY and settings.RESEND_INBOUND_WEBHOOK_SECRET)


def webhook_secret() -> str:
    """The `whsec_` secret Resend signs its webhook with (Svix)."""
    return str(settings.RESEND_INBOUND_WEBHOOK_SECRET)


def get_email(email_id: str) -> InboundEmail:
    """`GET /emails/receiving/{email_id}`. Raises EmailUnreadable, or
    InvalidInboundEmail when the id or the answer is not what Resend
    documents."""
    return parse_inbound_email(_get_json(f"/emails/receiving/{_path_id(email_id)}"))


def list_attachment_links(email_id: str) -> tuple[AttachmentLink, ...]:
    """`GET /emails/receiving/{email_id}/attachments`: each attachment's
    download link, valid for an hour. Raises EmailUnreadable or
    InvalidInboundEmail."""
    path = f"/emails/receiving/{_path_id(email_id)}/attachments?limit={_MAX_ATTACHMENT_LINKS}"
    return parse_attachment_links(_get_json(path))


def download(url: str, *, max_bytes: int) -> bytes | None:
    """An attachment's bytes from its signed link (no API key: the link is
    the credential), or None when it is larger than `max_bytes`. Raises
    EmailUnreadable."""
    content = _get(url, headers={}, max_bytes=max_bytes)
    return None if len(content) > max_bytes else content


def _path_id(email_id: str) -> str:
    if not _ID.fullmatch(email_id):
        raise InvalidInboundEmail()
    return quote(email_id, safe="")


def _get_json(path: str) -> Any:
    # Any: the parsed JSON, which the domain parser checks.
    headers = {"Authorization": f"Bearer {settings.RESEND_INBOUND_API_KEY}"}
    raw = _get(API_URL + path, headers=headers, max_bytes=MAX_EMAIL_BYTES)
    if len(raw) > MAX_EMAIL_BYTES:
        raise EmailUnreadable(200, "too_large", transient=False)
    try:
        return json.loads(raw)
    except ValueError:
        raise InvalidInboundEmail() from None


def _get(url: str, *, headers: dict[str, str], max_bytes: int) -> bytes:
    """The body, read up to one byte past `max_bytes` (so the caller can
    tell it is too large without reading it all)."""
    request = urllib.request.Request(
        url, headers={**headers, "User-Agent": USER_AGENT}, method="GET"
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects)
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            return bytes(response.read(max_bytes + 1))
    except urllib.error.HTTPError as exc:
        failure = _from_http(exc)
        exc.close()
    except (OSError, HTTPException) as exc:
        failure = _unreachable(exc)
    # Outside the except: the urllib error (its reason phrase, the URL with
    # its signature) is neither the cause nor the context.
    raise failure


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def _from_http(exc: urllib.error.HTTPError) -> EmailUnreadable:
    try:
        parsed = json.loads(exc.read(_MAX_ERROR_BODY))
    except (ValueError, OSError):
        parsed = None
    name = parsed.get("name") if isinstance(parsed, dict) else None
    category = name if isinstance(name, str) and _CATEGORY.fullmatch(name) else ""
    transient = exc.code >= 500 or exc.code == 429
    return EmailUnreadable(exc.code, category, transient=transient)


def _unreachable(exc: Exception) -> EmailUnreadable:
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    name = "timeout" if isinstance(reason, TimeoutError) else "unreachable"
    return EmailUnreadable(None, name, transient=True)

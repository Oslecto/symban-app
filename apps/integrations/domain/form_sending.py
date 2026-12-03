"""Sending a public form (K135.2, ADR-003): the limits its page enforces
and the keys it is counted and deduplicated by.

Nobody signs in to send a form, so nothing identifies a sender but its
connection: its IP only ever enters a key through an HMAC (sender_key),
never a row, a log line or the cache in clear.
"""

import hashlib
import hmac
import ipaddress
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from apps.integrations.domain.entities import IntegrationStatus
from apps.integrations.domain.public_form import PublicForm

# The page's own POST is a few KB: anything near this is not a person.
MAX_FORM_BODY_BYTES = 64 * 1024
# How long a page stays sendable: its submission token's age (ADR-003).
TOKEN_MAX_AGE = timedelta(hours=2)
# What "Blocked in the last 24 h" counts (K135.3 shows it).
BLOCKED_WINDOW = timedelta(hours=24)


@dataclass(frozen=True)
class RateLimit:
    """At most `limit` sendings per fixed `window`."""

    limit: int
    window: timedelta

    def bucket(self, name: str, at: datetime) -> str:
        """The counter `at` falls in: one per name and window."""
        seconds = int(self.window.total_seconds())
        return f"{name}:{int(at.timestamp()) // seconds}"


# Per connection and form (every POST), then per form (accepted sendings
# only, so junk cannot close a form to everyone: ADR-003, item 4).
SENDER_LIMIT = RateLimit(5, timedelta(minutes=10))
FORM_LIMIT = RateLimit(100, timedelta(hours=1))


class FormState(StrEnum):
    OPEN = "open"
    CLOSED = "closed"  # switched off: 410
    NOT_READY = "not_ready"  # no spam check on this instance: 503


class FormSent(StrEnum):
    SENT = "sent"  # recorded and queued for the worker
    DUPLICATE = "duplicate"  # the same page sent again: nothing new happens


class BlockedReason(StrEnum):
    """Why a sending was turned away without a row (only counted)."""

    SPAM_CHECK = "spam_check"
    TOO_MANY = "too_many"


@dataclass(frozen=True)
class FormPost:
    """What the page posts: its submission token, the Turnstile token and
    the fields as typed (names: subject, details, email, extra-<i>)."""

    token: str
    captcha: str
    values: Mapping[str, str]


@dataclass(frozen=True)
class FormSending:
    """What the page's POST says before its body is read: where it came
    from (its Origin header, None without one), this site's own origin and
    host name, the sender's IP, the declared length, and how to read the
    posted fields (only after the checks that need no body)."""

    origin: str | None
    own_origin: str
    hostname: str
    client_ip: str
    content_length: int | None
    read: Callable[[], FormPost]


_STATES = {
    IntegrationStatus.ON: FormState.OPEN,
    IntegrationStatus.OFF: FormState.CLOSED,
    IntegrationStatus.NEEDS_SPAM_CHECK: FormState.NOT_READY,
}


def form_state(status: IntegrationStatus) -> FormState:
    """A form's status is never NEEDS_SECRET (integration_status)."""
    return _STATES[status]


def extra_name(index: int) -> str:
    """The input name of the form's `index`-th extra field."""
    return f"extra-{index}"


def answers_from_post(form: PublicForm, values: Mapping[str, str]) -> dict[str, object]:
    """The posted fields as read_answers takes them; one not posted is
    empty. Anything else posted is not an answer and is left out."""
    return {
        "subject": values.get("subject", ""),
        "details": values.get("details", ""),
        "email": values.get("email", ""),
        "fields": {
            field.label: values.get(extra_name(index), "")
            for index, field in enumerate(form.extras)
        },
    }


def sender_key(secret: str, ip: str, public_id: str) -> str:
    """One connection's counter for one form: an HMAC, so the IP cannot be
    read back from the cache."""
    digest = hmac.new(secret.encode(), f"{public_id}\n{connection(ip)}".encode(), hashlib.sha256)
    return "sender:" + digest.hexdigest()


def connection(ip: str) -> str:
    """What counts as one sender: an IPv4 address, or an IPv6 /64 (one
    machine's subnet: anyone with IPv6 has a whole /64 to rotate through).
    A value that is not an IP is taken as it is."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if address.version == 6:
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


def submission_key(nonce: str) -> str:
    """The delivery key of one page's sending: the same page sent twice is
    one delivery (UNIQUE(integration, key))."""
    return "sha256:" + hashlib.sha256(nonce.encode()).hexdigest()


def client_ip(forwarded: str, remote_addr: str) -> str:
    """The sender's IP: the proxy's header when there is one (ADR-003,
    "Client IP"), else the socket's peer. In a list, the last hop is the
    one the proxy itself added; the ones before it the client may forge."""
    hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
    return hops[-1] if hops else remote_addr


def same_origin(origin: str | None, own_origin: str) -> bool:
    """A POST without an Origin header (not a browser) is let through to
    the spam check; one from any other origin is not the page's."""
    if not origin:
        return True
    return origin.strip().lower().removesuffix("/") == own_origin.lower()

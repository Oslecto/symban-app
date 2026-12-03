"""Symban's own onboarding events (K326, option D): each external sign-up
and its workspace's first milestones go, signed, to the public URL of an
integration, as any other system would send them. Pure: no Django, no I/O.

"External" is configuration, never an id in the code: the operator lists
the internal people (INTERNAL_USER_IDS). Their sign-ups, and anyone joining
a workspace one of them owns, send nothing.
"""

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from urllib.parse import urlsplit

# The sweep (every 10 minutes) tries a row again while it has attempts
# left and is younger than GIVE_UP_AFTER; a row `sending` for longer than
# STUCK_AFTER lost its worker and is tried again (the integration answers
# the repeat as a duplicate).
MAX_ATTEMPTS = 8
GIVE_UP_AFTER = timedelta(hours=24)
STUCK_AFTER = timedelta(minutes=10)
# Mirrors OnboardingEvent.last_error.
MAX_ERROR_LENGTH = 64
SIGNATURE_HEADER = "X-Symban-Signature"
REQUEST_ID_HEADER = "X-Request-Id"
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class OnboardingKind(StrEnum):
    SIGNUP = "signup"
    AGENT_CONNECTED = "agent_connected"
    FIRST_CARD = "first_card"


class OnboardingStatus(StrEnum):
    PENDING = "pending"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"


class SendOutcome(StrEnum):
    SENT = "sent"
    RETRY = "retry"  # ours or the network's: worth another try
    FAILED = "failed"  # the integration's configuration: a repeat is refused again


@dataclass(frozen=True)
class OnboardingPayload:
    """What one event says. Every event carries the person's block, so
    whichever arrives first can create the card."""

    kind: OnboardingKind
    user_id: int
    workspace_id: int
    workspace_name: str
    email: str
    method: str
    at: datetime

    def body(self) -> bytes:
        """The JSON the integration reads; the time in UTC, ISO 8601."""
        return json.dumps(
            {
                "event": self.kind.value,
                "user_id": self.user_id,
                "workspace": {"id": self.workspace_id, "name": self.workspace_name},
                "email": self.email,
                "method": self.method,
                "at": self.at.astimezone(UTC).isoformat(),
            }
        ).encode()

    def request_id(self) -> str:
        return request_id(self.kind, self.user_id)


def request_id(kind: OnboardingKind, user_id: int) -> str:
    """The integration's dedupe key: the same event of the same person is
    one delivery, however many times it is sent."""
    return f"onb-{kind.value}-{user_id}"


def signature(secret: str, body: bytes) -> str:
    """HMAC-SHA256 of the body, as a generic JSON integration checks it."""
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def is_external_signup(person_id: int, owner_id: int | None, internal_ids: frozenset[int]) -> bool:
    """Neither the person nor the oldest owner of the workspace they came
    into (themselves, in a workspace of their own) is internal."""
    return person_id not in internal_ids and owner_id not in internal_ids


def outcome(status: int | None) -> SendOutcome:
    """What an answer means: None is no answer (timeout, network). 200
    (duplicate) and 202 (accepted) took it; 429 and 5xx are worth a later
    try; anything else (401, 404, 410, 413, 415...) is the integration's
    configuration, which a repeat does not fix."""
    if status in (200, 202):
        return SendOutcome.SENT
    if status is None or status == 429 or status >= 500:
        return SendOutcome.RETRY
    return SendOutcome.FAILED


def error_name(status: int | None, timed_out: bool = False) -> str:
    """A short name for the row's last_error, never a body."""
    if status is not None:
        return f"http_{status}"
    return "timeout" if timed_out else "network"


def gives_up(attempts: int, occurred_at: datetime, now: datetime) -> bool:
    return attempts >= MAX_ATTEMPTS or now - occurred_at >= GIVE_UP_AFTER


def is_events_url(url: str) -> bool:
    """https, or http to this machine (development)."""
    parts = urlsplit(url)
    if parts.scheme == "https" and parts.hostname:
        return True
    return parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS

"""Creating an account from the public sign-up (K166, design approval #148).

Someone types an email and passes Cloudflare Turnstile; a link that works
once, for SIGNUP_LINK_LIFETIME, goes to that address; opening it proves
the address, and only then are a name and a password asked for. An
address that already has an account gets an email saying so instead of
the link. The page answers the same in every case, so it never tells
whether an address has an account.

The link's token is never stored, only its hash (as an invitation's).
Nothing identifies who asks but their connection and the address typed:
both only ever enter a rate-limit counter through an HMAC, never in clear.
"""

import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta

from apps.integrations.domain.form_sending import RateLimit, sender_key
from apps.workspaces.domain.acceptance import MAX_USERNAME_LENGTH
from apps.workspaces.domain.entities import Role

SIGNUP_LINK_LIFETIME = timedelta(hours=24)
# The Turnstile widget's data-action on the sign-up page: a token made for
# the public form's widget is refused here (captcha_gateway checks it).
CAPTCHA_ACTION = "signup"
# Per connection (an IPv4 address or an IPv6 /64) and per address typed.
# A request over any of them sends nothing and answers as if it had.
IP_LIMIT = RateLimit(5, timedelta(hours=1))
EMAIL_HOUR_LIMIT = RateLimit(3, timedelta(hours=1))
EMAIL_DAY_LIMIT = RateLimit(10, timedelta(days=1))


@dataclass(frozen=True)
class SignupRequest:
    """What the sign-up page posts, and where it came from."""

    email: str
    # The Turnstile widget's one-use token.
    captcha: str
    client_ip: str
    # This site's host, which Turnstile's answer must name.
    hostname: str
    # K208: the visitor's device cookie, when it may be sent.
    device_id: str | None = None


@dataclass(frozen=True)
class SignupInvitation:
    """A pending invitation for the address that signs up: the page offers
    to join its workspace instead of starting one."""

    id: int
    workspace_name: str
    # None when the person who invited was deleted since.
    invited_by: str | None
    role: Role


@dataclass(frozen=True)
class SignupPage:
    """What the opened link shows: the proven address, not editable, and
    the invitation to join, if there is one."""

    email: str
    invitation: SignupInvitation | None


def ip_bucket(secret: str, ip: str) -> str:
    """The connection's sign-up counter name: an HMAC, so the IP cannot be
    read back from the cache. An IPv6 /64 is one connection (sender_key)."""
    return "signup:" + sender_key(secret, ip, "signup")


def email_bucket(secret: str, email: str) -> str:
    """The address's sign-up counter name: an HMAC of the normalised
    address, never the address."""
    digest = hmac.new(secret.encode(), f"signup-email\n{email}".encode(), hashlib.sha256)
    return "signup:email:" + digest.hexdigest()


def expires_at(created_at: datetime) -> datetime:
    return created_at + SIGNUP_LINK_LIFETIME


def is_usable(expires: datetime, used_at: datetime | None, now: datetime) -> bool:
    return used_at is None and now < expires


def idempotency_key(pending_id: int) -> str:
    """The key Resend dedupes one sign-up email by: one request, one email,
    replays included."""
    return f"signup/{pending_id}"


def username_for(email: str, pending_id: int) -> str:
    """The new account's username: its email (people sign in by email; the
    username only shows in the admin), or, for an email longer than a
    username may be, one named after the sign-up row."""
    if len(email) <= MAX_USERNAME_LENGTH:
        return email
    return f"signup-{pending_id}"

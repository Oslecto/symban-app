"""Sign-up rows (K166.1) and the token of their link.

The token is an HMAC, under SECRET_KEY, of a random salt stored per row,
as an invitation's: the worker rebuilds the same link on every retry, and
the row alone (a database leak) does not open it. Only its hash is stored.
"""

import base64
import secrets
from datetime import datetime

from django.conf import settings
from django.db.models import QuerySet
from django.utils.crypto import salted_hmac

from apps.workspaces.domain.exceptions import PendingSignupNotFound
from apps.workspaces.domain.invitations import hash_token
from apps.workspaces.domain.signup import expires_at
from apps.workspaces.models import PendingSignup

_KEY_SALT = "apps.workspaces.signup"
# Where the emailed link lands. K166.2 adds the page at this path.
LINK_PATH = "/signup/{token}/"


def enabled() -> bool:
    """SIGNUP_ENABLED: off unless switched on (config/settings/base.py)."""
    return bool(settings.SIGNUP_ENABLED)


def _token(salt: str) -> str:
    digest = salted_hmac(_KEY_SALT, salt, algorithm="sha256").digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def create(email: str, at: datetime, device_id: str | None = None) -> int:
    """A sign-up for `email` (normalised) whose link expires a day after `at`."""
    salt = secrets.token_urlsafe(32)
    return int(
        PendingSignup.objects.create(
            email=email,
            device_id=device_id or "",
            token_salt=salt,
            token_hash=hash_token(_token(salt)),
            expires_at=expires_at(at),
        ).pk
    )


def get(pending_id: int) -> PendingSignup:
    """Raises PendingSignupNotFound (purged)."""
    try:
        return PendingSignup.objects.get(pk=pending_id)
    except PendingSignup.DoesNotExist as exc:
        raise PendingSignupNotFound() from exc


def claim(pending_id: int, at: datetime) -> bool:
    """Compare-and-set NULL -> `at` on sent_at of an unused, unexpired row:
    True for the one run that may send its email; False when another run
    did (a replay), or the link expired or was used meanwhile."""
    claimed = PendingSignup.objects.filter(
        pk=pending_id, sent_at__isnull=True, used_at__isnull=True, expires_at__gt=at
    ).update(sent_at=at)
    return claimed == 1


def release(pending_id: int) -> None:
    """Undo a claim whose email did not go out, so reprocessing the job
    sends it."""
    PendingSignup.objects.filter(pk=pending_id).update(sent_at=None)


def link_for(pending: PendingSignup) -> str:
    """The absolute link of the sign-up. The host is PUBLIC_BASE_URL, never
    a request's Host (a poisoned Host would send the token elsewhere)."""
    return settings.PUBLIC_BASE_URL + LINK_PATH.format(token=_token(pending.token_salt))


def _usable(token: str, at: datetime) -> "QuerySet[PendingSignup]":
    """The sent, unused, unexpired row whose link carries `token` (at most
    one: the hash is unique)."""
    return PendingSignup.objects.filter(
        token_hash=hash_token(token),
        sent_at__isnull=False,
        used_at__isnull=True,
        expires_at__gt=at,
    )


def find_usable(token: str, at: datetime) -> PendingSignup | None:
    """None for a wrong, expired or used link alike."""
    return _usable(token, at).first()


def take(token: str, at: datetime) -> PendingSignup | None:
    """Compare-and-set used_at NULL -> `at` on the row of `token`: the one
    call that may use the link gets the row back; every other (a replay, a
    second tab, a race) gets None. Inside the caller's transaction, so a
    refusal raised after it makes the link usable again."""
    if _usable(token, at).update(used_at=at) != 1:
        return None
    return PendingSignup.objects.get(token_hash=hash_token(token))


def delete_expired(at: datetime) -> int:
    deleted, _ = PendingSignup.objects.filter(expires_at__lte=at).delete()
    return deleted

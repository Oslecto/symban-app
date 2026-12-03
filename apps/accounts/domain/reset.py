"""Who may get a password reset email, and how often (K117, approval #45,
decisions 6 and 7)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from apps.accounts.domain.exceptions import BlankResetEmail

# At most one email per account in this window: the button must not turn
# into a way to flood someone's inbox (or spend the relay's quota).
RESEND_WINDOW = timedelta(minutes=5)


@dataclass(frozen=True)
class ResetCandidate:
    """An account whose email matches the one typed, without case."""

    user_id: int
    is_active: bool
    has_usable_password: bool


def eligible_user(candidates: Sequence[ResetCandidate]) -> int | None:
    """The one account a reset link may go to, or None.

    Two accounts with the same email: the sign-in page refuses both
    (core.auth_backends.EmailBackend), so a link would set a password
    nobody can use; nobody gets one. An inactive account or one without a
    usable password (signs in some other way) gets none either.
    """
    if len(candidates) != 1:
        return None
    [candidate] = candidates
    if candidate.is_active and candidate.has_usable_password:
        return candidate.user_id
    return None


def may_send(last_requested_at: datetime | None, now: datetime) -> bool:
    """Whether a new email may go to an account whose last one was asked
    for at `last_requested_at` (None: never)."""
    return last_requested_at is None or now - last_requested_at >= RESEND_WINDOW


# How long a request row is kept: well past RESEND_WINDOW, which reads the
# rows; the daily purge deletes the older ones.
KEEP_FOR = timedelta(days=1)


def normalize_email(email: str) -> str:
    """The email a reset was asked for, trimmed and lowercased (accounts are
    matched without case). Raises BlankResetEmail: a blank email would
    match every account that has none."""
    normalized = email.strip().lower()
    if not normalized:
        raise BlankResetEmail()
    return normalized


def idempotency_key(reset_email_id: int) -> str:
    """The key Resend dedupes one reset request's email by (K127): stable
    across every send of that row, replays included, and unique per row."""
    return f"password-reset/{reset_email_id}"

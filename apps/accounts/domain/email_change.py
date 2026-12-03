"""Changing the email a person signs in with (K156.3).

The login email stays until a link sent only to the new address is opened.
The link's token is stored as a hash. Refusals never say that another
account has an address.
"""

import hashlib
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta

from apps.accounts.domain.exceptions import (
    BlankCurrentPassword,
    CurrentPasswordIncorrect,
    InvalidLoginEmail,
)

EMAIL_MAX_LENGTH = 254
PASSWORD_MAX_LENGTH = 4096
# Five wrong current passwords, then the checks stop for this long. Login
# itself has no attempt ceiling (EmailBackend only runs check_password);
# this bound is what keeps a signed-in session from guessing without a limit.
PASSWORD_ATTEMPT_LIMIT = 5
PASSWORD_ATTEMPT_WINDOW = timedelta(minutes=15)
# Confirmation mail (the first request and every resend). Five an hour from
# one person, three an hour to one address: the same order as an owner's
# invitation cap (K145, 5/hour), tightened per inbox so a cancel-and-request
# loop or a resend cannot fill it. The window starts at the first send.
CONFIRMATION_USER_MAX = 5
CONFIRMATION_ADDRESS_MAX = 3
CONFIRMATION_WINDOW = timedelta(hours=1)
# Same length as a password reset link: long enough to open the mail, short
# enough that a forgotten link dies.
EMAIL_CHANGE_LIFETIME = timedelta(hours=1)


@dataclass(frozen=True)
class EmailChangePending:
    """The address waiting for confirmation, and whether this request sent
    a new link (`sent` is false when one was already waiting)."""

    email: str
    sent: bool


def _has_control_character(value: str) -> bool:
    """Cc (NUL, tab, newline) or Cf (zero-width, bidi overrides): neither
    belongs in an address, and a NUL would make Postgres raise."""
    return any(unicodedata.category(character).startswith("C") for character in value)


def _is_login_email(email: str) -> bool:
    if email.count("@") != 1 or any(character.isspace() for character in email):
        return False
    local, domain = email.split("@")
    if not local or len(local) > 64 or not domain:
        return False
    labels = domain.split(".")
    if len(labels) < 2 or len(labels[-1]) < 2:
        return False
    return all(label and not label.startswith("-") and not label.endswith("-") for label in labels)


def normalize_login_email(email: str) -> str:
    """The login email to store: trimmed and lowercased (sign-in matches
    without case). Raises InvalidLoginEmail."""
    if _has_control_character(email):
        raise InvalidLoginEmail("Enter a valid email address.")
    stripped = email.strip()
    if not stripped:
        raise InvalidLoginEmail("Enter the new email.")
    normalized = stripped.lower()
    if len(normalized) > EMAIL_MAX_LENGTH or not _is_login_email(normalized):
        raise InvalidLoginEmail("Enter a valid email address.")
    return normalized


def same_login_email(current: str, new: str) -> bool:
    """`new` is already normalized. The stored address may not be."""
    return current.strip().lower() == new


def screen_current_password(password: str) -> None:
    """Refuse a value that must not reach the password hasher.

    Empty is the field's own message. A NUL or a huge value is refused as
    a wrong password: the message quotes nothing that was typed.
    """
    if password == "":
        raise BlankCurrentPassword()
    if "\x00" in password or len(password) > PASSWORD_MAX_LENGTH:
        raise CurrentPasswordIncorrect()


def password_checks_blocked(failures: int) -> bool:
    return failures >= PASSWORD_ATTEMPT_LIMIT


def confirmation_sends_blocked(user_sends: int, address_sends: int) -> bool:
    """True when this person, or this address, has already had its hour."""
    return user_sends >= CONFIRMATION_USER_MAX or address_sends >= CONFIRMATION_ADDRESS_MAX


def hash_token(token: str) -> str:
    """What the database keeps of a confirmation token. A plain SHA-256 is
    enough: the token is 256 random-looking bits, so there is nothing to
    brute-force, unlike a password."""
    return hashlib.sha256(token.encode()).hexdigest()


def expires_at(sent_at: datetime) -> datetime:
    return sent_at + EMAIL_CHANGE_LIFETIME


def is_expired(expires: datetime, now: datetime) -> bool:
    return now >= expires


def confirmation_idempotency_key(pending_id: int, token_hash: str) -> str:
    """One key per link. Resend makes a new token, so it is a new email;
    a replay of the same link is not."""
    return f"email-change-confirm/{pending_id}/{token_hash}"


def notice_idempotency_key(pending_id: int) -> str:
    """One notice per pending change. A new request is a new row."""
    return f"email-change-notice/{pending_id}"

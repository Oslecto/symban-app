"""Email to a board (K136): an integration whose deliveries are emails sent
to its own address, `<slug>-<token>@in.symban.app`, received by Resend on
that subdomain and announced to `POST /hooks/email/resend/` by a webhook
signed the Svix way.

The webhook carries metadata only (who sent it, to whom, the subject and
Resend's id of the email); the body is read later by the worker (K136.2).
The token after the address's last hyphen is the integration's credential
(only it is looked up: the slug is cosmetic, so renaming keeps the address),
and the allowed senders decide whose email is taken (none by default).
"""

import base64
import binascii
import hashlib
import hmac
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.utils import parseaddr
from enum import StrEnum

from apps.integrations.domain.deliveries import Extracted, delivery_key
from apps.integrations.domain.email_content import SENDER_NOT_ALLOWED
from apps.integrations.domain.exceptions import (
    InvalidEmailSettings,
    InvalidInboundEmail,
    NoSenderToAllow,
)

# Resend receives on this subdomain only (approval #55): spam to any other
# address of symban.app never reaches the inbound webhook.
EMAIL_DOMAIN = "in.symban.app"
# No 0/o, 1/i/l: an address read aloud or retyped stays right. Lowercase:
# mail systems may change the case of the local part. 10 characters of 31
# are about 50 bits, too many to guess.
ADDRESS_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # pragma: allowlist secret
ADDRESS_TOKEN_LENGTH = 10
MAX_SLUG_LENGTH = 20
# A name with no letter or digit left still gets a readable address.
FALLBACK_SLUG = "inbox"
MAX_ALLOWED_SENDERS = 50
# RFC 5321's longest address.
MAX_SENDER_LENGTH = 254
# What the delivery log keeps of a subject (7 days, for "Allow sender").
MAX_LOGGED_SUBJECT = 120
RECEIVED_EVENT = "email.received"
# Svix's own libraries allow five minutes either way: a captured request
# replays for no longer than that, and the Message-ID dedupes within it.
SIGNATURE_TOLERANCE = timedelta(minutes=5)
# Unix seconds have 10 digits until the year 2286: anything longer is not a
# time (and a few thousand digits would crash int() or the float compare).
MAX_TIMESTAMP_DIGITS = 12
SECRET_PREFIX = "whsec_"  # pragma: allowlist secret
_SIGNATURE_VERSION = "v1"
_RECIPIENT_FIELDS = ("to", "cc", "bcc", "received_for")
_DOMAIN_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
_LOCAL_PART = re.compile(r"^[a-z0-9!#$%&'*+/=?^_`{|}~.-]+$")


class ReplyMode(StrEnum):
    """What a reply in an email's thread does: comment on its task, or
    make a task of its own."""

    COMMENT = "comment"
    NEW = "new"


@dataclass(frozen=True)
class EmailSettings:
    """Whose email is taken and what replies do. Nobody's until a sender is
    listed or `accept_any` is chosen (K136, decision 7)."""

    allowed_senders: tuple[str, ...] = ()
    accept_any: bool = False
    replies: ReplyMode = ReplyMode.COMMENT
    keep_attachments: bool = True


DEFAULT_EMAIL = EmailSettings()


@dataclass(frozen=True)
class EmailEdit:
    """What an edit changes; a part left None keeps its value."""

    allowed_senders: tuple[str, ...] | None = None
    accept_any: bool | None = None
    replies: ReplyMode | None = None
    keep_attachments: bool | None = None


@dataclass(frozen=True)
class ReceivedEmail:
    """The metadata of one `email.received` event: no body, no headers."""

    email_id: str
    message_id: str
    sender: str
    recipients: tuple[str, ...]
    subject: str


def svix_signature_matches(
    secret: str, *, msg_id: str, timestamp: str, body: bytes, signatures: str, now: datetime
) -> bool:
    """Whether one of the space-separated `v1,<base64>` signatures is the
    HMAC-SHA256 of `{msg_id}.{timestamp}.{body}` keyed with the base64 part
    of the `whsec_` secret, sent within SIGNATURE_TOLERANCE of `now`
    (docs.svix.com, "Verifying payloads manually"). Compared in constant
    time."""
    key = _secret_key(secret)
    if key is None or not _is_seconds(timestamp):
        return False
    if abs(now.timestamp() - int(timestamp)) > SIGNATURE_TOLERANCE.total_seconds():
        return False
    signed = f"{msg_id}.{timestamp}.".encode() + body
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest())
    matched = False
    for signature in signatures.split():
        version, _, given = signature.partition(",")
        # Every candidate is compared: the time taken says nothing of which.
        matched |= hmac.compare_digest(given.encode(), expected) and version == _SIGNATURE_VERSION
    return matched


def _is_seconds(timestamp: str) -> bool:
    return timestamp.isascii() and timestamp.isdigit() and len(timestamp) <= MAX_TIMESTAMP_DIGITS


def _secret_key(secret: str) -> bytes | None:
    if not secret.startswith(SECRET_PREFIX):
        return None
    try:
        key = base64.b64decode(secret.removeprefix(SECRET_PREFIX), validate=True)
    except binascii.Error:
        return None
    return key or None


def parse_received_email(payload: object) -> ReceivedEmail | None:
    """The metadata of an `email.received` event (resend.com/docs,
    "Receiving emails"); None for any other event type. Raises
    InvalidInboundEmail when its shape is not the documented one."""
    if not isinstance(payload, dict) or not isinstance(payload.get("type"), str):
        raise InvalidInboundEmail()
    if payload["type"] != RECEIVED_EVENT:
        return None
    data = payload.get("data")
    if not isinstance(data, dict):
        raise InvalidInboundEmail()
    email_id, sender = data.get("email_id"), data.get("from")
    if not isinstance(email_id, str) or not email_id or not isinstance(sender, str):
        raise InvalidInboundEmail()
    return ReceivedEmail(
        email_id=email_id,
        message_id=_optional_text(data, "message_id"),
        sender=sender,
        recipients=tuple(r for name in _RECIPIENT_FIELDS for r in _addresses(data, name)),
        subject=_optional_text(data, "subject"),
    )


def _optional_text(data: dict[str, object], name: str) -> str:
    value = data.get(name, "")
    if not isinstance(value, str):
        raise InvalidInboundEmail()
    return value


def _addresses(data: dict[str, object], name: str) -> list[str]:
    value = data.get(name, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise InvalidInboundEmail()
    return value


def address_slug(name: str) -> str:
    """The integration's name as the cosmetic start of its address: ASCII
    letters and digits, words joined by hyphens, at most MAX_SLUG_LENGTH."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    words = re.findall(r"[a-z0-9]+", ascii_name.lower())
    slug = "-".join(words)[:MAX_SLUG_LENGTH].strip("-")
    return slug or FALLBACK_SLUG


def email_address(name: str, token: str) -> str:
    return f"{address_slug(name)}-{token}@{EMAIL_DOMAIN}"


def masked_email_address(name: str) -> str:
    """The address without its token: what MCP shows (the token is the
    credential, UI-only like an integration's secret)."""
    return f"{address_slug(name)}-••••@{EMAIL_DOMAIN}"


def is_address_token(value: str) -> bool:
    return len(value) == ADDRESS_TOKEN_LENGTH and all(c in ADDRESS_ALPHABET for c in value)


def address_token_of(recipient: str) -> str | None:
    """The token of an address on EMAIL_DOMAIN (the part after the last
    hyphen of its local part, any case); None for any other address."""
    local, at, domain = parseaddr(recipient)[1].lower().rpartition("@")
    if not at or domain != EMAIL_DOMAIN:
        return None
    token = local.rpartition("-")[2]
    return token if is_address_token(token) else None


def sender_allowed(sender: str, settings: EmailSettings) -> bool:
    """Whether email from `sender` (a From header) is taken: anyone's with
    `accept_any`, else only a listed address or a listed `@domain` (exact,
    not its subdomains)."""
    if settings.accept_any:
        return True
    address = parseaddr(sender)[1].lower()
    _, at, domain = address.rpartition("@")
    if not at:
        return False
    return address in settings.allowed_senders or f"@{domain}" in settings.allowed_senders


def offers_allow_sender(reason: str, sender: str, settings: EmailSettings) -> bool:
    """Whether a refused email's row offers "Allow sender" (K136.3): it was
    turned away for its sender, the sender was logged, and the settings
    still refuse that sender."""
    try:
        allowed = sender_to_allow(reason, sender)
    except NoSenderToAllow:
        return False
    return not sender_allowed(allowed, settings)


def sender_to_allow(reason: str, sender: str) -> str:
    """The sender "Allow sender" lets in, from a refused email's log entry:
    only one turned away for its sender (K136.3). Raises NoSenderToAllow."""
    if reason != SENDER_NOT_ALLOWED or not sender:
        raise NoSenderToAllow()
    return sender.strip().lower()


def allowing(sender: str, settings: EmailSettings) -> EmailEdit:
    """The edit that adds `sender` to the allowed senders, keeping the
    rest (a sender already listed changes nothing). Raises
    InvalidEmailSettings past MAX_ALLOWED_SENDERS or for a bad address."""
    return parse_email_edit({"allowed_senders": [*settings.allowed_senders, sender]})


def email_json(settings: EmailSettings) -> dict[str, object]:
    return {
        "allowed_senders": list(settings.allowed_senders),
        "accept_any": settings.accept_any,
        "replies": settings.replies.value,
        "keep_attachments": settings.keep_attachments,
    }


def parse_email(value: object) -> EmailSettings:
    """Stored settings (email_json) back; they were valid when saved."""
    return apply_email_edit(parse_email_edit(value), DEFAULT_EMAIL)


def parse_email_edit(value: object) -> EmailEdit:
    """An edit from JSON: any of allowed_senders (addresses or `@domain`,
    at most MAX_ALLOWED_SENDERS, normalized to lowercase, repeats dropped),
    accept_any, replies (comment|new) and keep_attachments. Raises
    InvalidEmailSettings."""
    known = {"allowed_senders", "accept_any", "replies", "keep_attachments"}
    if not isinstance(value, dict) or not value or not set(value) <= known:
        raise InvalidEmailSettings(
            "Give an object with any of allowed_senders, accept_any, replies and keep_attachments."
        )
    return EmailEdit(
        allowed_senders=_senders(value["allowed_senders"]) if "allowed_senders" in value else None,
        accept_any=_flag(value, "accept_any"),
        replies=_replies(value["replies"]) if "replies" in value else None,
        keep_attachments=_flag(value, "keep_attachments"),
    )


def apply_email_edit(edit: EmailEdit, current: EmailSettings) -> EmailSettings:
    return EmailSettings(
        allowed_senders=_or(edit.allowed_senders, current.allowed_senders),
        accept_any=_or(edit.accept_any, current.accept_any),
        replies=_or(edit.replies, current.replies),
        keep_attachments=_or(edit.keep_attachments, current.keep_attachments),
    )


def _senders(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise InvalidEmailSettings("allowed_senders must be a list.")
    if len(value) > MAX_ALLOWED_SENDERS:
        raise InvalidEmailSettings(f"At most {MAX_ALLOWED_SENDERS} allowed senders.")
    return tuple(dict.fromkeys(_sender(item) for item in value))


def _sender(value: object) -> str:
    sender = value.strip().lower() if isinstance(value, str) else ""
    local, at, domain = sender.rpartition("@")
    labels = domain.split(".")
    valid = (
        bool(at)
        and len(sender) <= MAX_SENDER_LENGTH
        and (local == "" or _LOCAL_PART.match(local) is not None)
        and "@" not in local
        and len(labels) > 1
        and all(_DOMAIN_LABEL.match(label) for label in labels)
    )
    if not valid:
        raise InvalidEmailSettings(
            "Each allowed sender is an address (ana@example.com) or a domain (@example.com)."
        )
    return sender


def _flag(value: dict[str, object], name: str) -> bool | None:
    if name not in value:
        return None
    flag = value[name]
    if not isinstance(flag, bool):
        raise InvalidEmailSettings(f"{name} must be true or false.")
    return flag


def _replies(value: object) -> ReplyMode:
    if value not in tuple(ReplyMode):
        raise InvalidEmailSettings("replies must be comment or new.")
    return ReplyMode(str(value))


def _or[T](new: T | None, old: T) -> T:
    return old if new is None else new


def email_key(message_id: str, email_id: str) -> str:
    """What makes two emails the same one: the Message-ID (without its
    angle brackets, lowercase), else Resend's email id. Resending a message
    keeps its Message-ID, so it is not taken twice."""
    normalized = message_id.strip().strip("<>").strip().lower()
    return delivery_key(normalized or email_id, email_id.encode())


def logged_extract(received: ReceivedEmail) -> Extracted:
    """What the delivery keeps until the worker reads the email (K136.2):
    the sender's address and a one-line subject for the log, and the email's
    id. Never the body (ADR-002, item 4)."""
    subject = " ".join(received.subject.split())[:MAX_LOGGED_SUBJECT]
    return Extracted(
        title=subject,
        description="",
        group="",
        sender=parseaddr(received.sender)[1].lower(),
        email_id=received.email_id,
    )

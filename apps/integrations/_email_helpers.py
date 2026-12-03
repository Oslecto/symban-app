"""Test helpers for email to a board (K136): Resend's `email.received`
event and the Svix headers that sign it."""

import base64
import hashlib
import hmac
import json
from datetime import datetime

from django.utils import timezone

from apps.integrations.domain.email import EMAIL_DOMAIN

INBOUND_KEY = b"resend-inbound-signing-key-01234"
INBOUND_SECRET = "whsec_" + base64.b64encode(INBOUND_KEY).decode()  # pragma: allowlist secret
INBOUND_SETTINGS = {
    "RESEND_INBOUND_API_KEY": "re_inbound_test",  # pragma: allowlist secret
    "RESEND_INBOUND_WEBHOOK_SECRET": INBOUND_SECRET,
}
ADDRESS_TOKEN = "k7m2q9xd4r"


def address(token: str = ADDRESS_TOKEN, slug: str = "alerts") -> str:
    return f"{slug}-{token}@{EMAIL_DOMAIN}"


def email_event(**data: object) -> bytes:
    """The body of an `email.received` webhook as Resend documents it
    (metadata only), with `data` overriding its fields."""
    fields: dict[str, object] = {
        "email_id": "56761188-7520-42d8-8898-ff6fc54ce618",
        "created_at": "2026-11-09T12:00:00.000Z",
        "from": "Ana <ana@example.com>",
        "to": [address()],
        "cc": [],
        "bcc": [],
        "received_for": [],
        "message_id": "<111-222-333@email.example.com>",
        "subject": "Disk full on db-1",
        "attachments": [],
    }
    event = {"type": "email.received", "created_at": "2026-11-09T12:00:01.000Z"}
    return json.dumps({**event, "data": fields | data}).encode()


def svix_headers(
    body: bytes, *, msg_id: str = "msg_2KWPBgLlAfxdpx2AI54pPJ85f4W", at: datetime | None = None
) -> dict[str, str]:
    """The headers Svix signs `body` with, sent at `at` (now by default)."""
    timestamp = str(int((at or timezone.now()).timestamp()))
    signed = f"{msg_id}.{timestamp}.".encode() + body
    digest = hmac.new(INBOUND_KEY, signed, hashlib.sha256).digest()
    return {
        "svix-id": msg_id,
        "svix-timestamp": timestamp,
        "svix-signature": "v1," + base64.b64encode(digest).decode(),
    }

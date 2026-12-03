"""How a delivery proves it comes from the provider (ADR-002, item 2): an
HMAC-SHA256 of the raw body in a header the preset names, or a bearer
token. Both compared in constant time."""

import base64
import hashlib
import hmac
from dataclasses import dataclass
from enum import StrEnum

from apps.integrations.domain.entities import Preset

# Secrets and tokens Symban generates start with it, so a leaked one is
# recognizable and core/observability.py scrubs it. A provider's own pasted
# secret has no scheme.
SECRET_SCHEME = "symh_"  # pragma: allowlist secret


class SignatureEncoding(StrEnum):
    HEX = "hex"
    BASE64 = "base64"


@dataclass(frozen=True)
class Signing:
    """Where a preset's provider puts the signature (an HMAC-SHA256 of the
    raw body, with `prefix`, in `encoding`) and the delivery id: a header,
    or a path in the body for providers that send it there."""

    header: str
    prefix: str
    encoding: SignatureEncoding
    delivery_id_header: str = ""
    delivery_id_path: str = ""


# K134 Dev note: fixed per preset, not columns, until a screen edits them.
# Each provider's, from its own documentation (K134.4, docs/integrations.md):
# none of them signs a timestamp, so there is no time window to check; the
# provider's delivery id is the replay guard (deduplicated for 7 days).
PRESET_SIGNING: dict[Preset, Signing] = {
    Preset.GENERIC_JSON: Signing(
        "X-Symban-Signature", "sha256=", SignatureEncoding.HEX, "X-Request-Id"
    ),
    # Keyed with the Client Secret of the Sentry integration.
    Preset.SENTRY: Signing("Sentry-Hook-Signature", "", SignatureEncoding.HEX, "Request-ID"),
    Preset.GITHUB_ISSUES: Signing(
        "X-Hub-Signature-256", "sha256=", SignatureEncoding.HEX, "X-GitHub-Delivery"
    ),
    Preset.TYPEFORM: Signing(
        "Typeform-Signature", "sha256=", SignatureEncoding.BASE64, delivery_id_path="event_id"
    ),
    # Tally's sample signs JSON.stringify of the parsed body; Tally sends
    # that same compact JSON, so the raw body is what we check.
    Preset.TALLY: Signing(
        "Tally-Signature", "", SignatureEncoding.BASE64, delivery_id_path="eventId"
    ),
}


def issue_secret(random_part: str) -> str:
    return SECRET_SCHEME + random_part


def hash_secret(raw: str) -> str:
    """A token is stored only as this hash (ADR-002, Consequences)."""
    return hashlib.sha256(raw.encode()).hexdigest()


def signature_matches(secret: str, body: bytes, given: str, signing: Signing) -> bool:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).digest()
    if signing.encoding is SignatureEncoding.HEX:
        expected, given = digest.hex(), given.strip().lower()
    else:
        expected, given = base64.b64encode(digest).decode(), given.strip()
    return hmac.compare_digest((signing.prefix + expected).encode(), given.encode())


def bearer_matches(token_hash: str, authorization: str) -> bool:
    scheme, _, raw = authorization.strip().partition(" ")
    if scheme.lower() != "bearer" or not raw.strip():
        return False
    return hmac.compare_digest(hash_secret(raw.strip()).encode(), token_hash.encode())

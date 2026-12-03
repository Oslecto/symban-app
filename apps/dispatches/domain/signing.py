"""How kanban.ia signs an outbound webhook, and how an agent checks it.

The signed string is `<timestamp>.<raw body>`, so a captured request cannot
be replayed later with a fresh timestamp. docs/webhooks.md shows the same
check for agents; verify_signature is that snippet, kept honest by tests.
"""

import hashlib
import hmac

from core.ids import parse_positive_id

# How old a signature an agent should still accept. Documented for agents;
# kanban.ia itself never verifies (there is no inbound webhook).
TOLERANCE_SECONDS = 300


def signature_header(secret: str, timestamp: int, body: bytes) -> str:
    """The X-Symban-Signature value: `sha256=<hex HMAC of timestamp.body>`."""
    signed = str(timestamp).encode() + b"." + body
    digest = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(secret: str, header: str, timestamp: str, body: bytes, now: int) -> bool:
    """What a receiving agent does: recompute, compare in constant time and
    refuse timestamps outside the tolerance."""
    seconds = parse_positive_id(timestamp)
    if seconds is None or abs(now - seconds) > TOLERANCE_SECONDS:
        return False
    return hmac.compare_digest(header, signature_header(secret, seconds, body))

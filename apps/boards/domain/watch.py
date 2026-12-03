"""The board's public version URL (K284): a secret link that tells anyone
holding it only *that* the board changed, so a script can wake an agent
without a token. The key is the whole credential: it is random, compared
in constant time, and never enters a log line or the cache in clear.
"""

import hashlib
import hmac
from datetime import datetime, timedelta

from apps.integrations.domain.form_sending import RateLimit, connection

# secrets.token_urlsafe(WATCH_KEY_BYTES): 43 URL-safe characters.
WATCH_KEY_BYTES = 32

# Per connection and board, wrong keys included (K284.2): a watcher
# polling every 10 s fits, and guessing keys gets no fresh counter.
WATCH_LIMIT = RateLimit(6, timedelta(minutes=1))


def key_matches(stored: str | None, given: str) -> bool:
    """Whether `given` is the board's key, in constant time. Compared as
    UTF-8 bytes: compare_digest refuses non-ASCII str, and a URL can carry
    any character."""
    if stored is None:
        return False
    return hmac.compare_digest(stored.encode(), given.encode())


def watcher_name(secret: str, ip: str, board_id: int) -> str:
    """One watcher's counter: an HMAC, so the IP cannot be read back from
    the cache."""
    message = f"{board_id}\n{connection(ip)}".encode()
    return "watch:" + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def retry_after(at: datetime) -> int:
    """Seconds until WATCH_LIMIT's window that holds `at` ends."""
    seconds = int(WATCH_LIMIT.window.total_seconds())
    return seconds - int(at.timestamp()) % seconds

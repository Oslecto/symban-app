"""The public forms' counters (K135.2, ADR-003), in the "ratelimit" cache:
the Redis the channel layer already uses in production, per-process memory
without it. Nothing here reaches the database: a sending turned away
writes no row, it only bumps a counter.

Keys never carry an IP in clear (domain/form_sending.sender_key).
"""

from datetime import datetime, timedelta

from django.core.cache import caches
from redis.exceptions import RedisError

from apps.integrations.domain.exceptions import RateLimitUnavailable
from apps.integrations.domain.form_sending import BLOCKED_WINDOW, BlockedReason, RateLimit

_HOUR = timedelta(hours=1)
_BLOCKED = RateLimit(limit=0, window=_HOUR)


def hit(limit: RateLimit, name: str, at: datetime) -> int:
    """Count one sending in `name`'s window at `at`; the count so far,
    this one included. Raises RateLimitUnavailable."""
    return _incr(limit.bucket(name, at), limit.window)


def count_blocked(public_id: str, reason: BlockedReason, at: datetime) -> None:
    """One more sending of the form turned away for `reason`, in hourly
    buckets kept a day. Raises RateLimitUnavailable."""
    _incr(_BLOCKED.bucket(f"blocked:{public_id}:{reason.value}", at), BLOCKED_WINDOW + _HOUR)


def blocked_since(public_id: str, at: datetime) -> dict[BlockedReason, int]:
    """The form's sendings turned away in the BLOCKED_WINDOW up to `at`,
    by reason (whole hours: the oldest hour may be partly outside it).
    Raises RateLimitUnavailable."""
    hours = int(BLOCKED_WINDOW / _HOUR)
    counts = {}
    for reason in BlockedReason:
        keys = [
            _BLOCKED.bucket(f"blocked:{public_id}:{reason.value}", at - _HOUR * back)
            for back in range(hours)
        ]
        counts[reason] = sum(_get_many(keys).values())
    return counts


def _incr(key: str, ttl: timedelta) -> int:
    cache = caches["ratelimit"]
    seconds = int(ttl.total_seconds())
    try:
        cache.add(key, 0, timeout=seconds)
        try:
            return int(cache.incr(key))
        except ValueError:
            # The key expired between add and incr: this is its first hit.
            cache.set(key, 1, timeout=seconds)
            return 1
    except RedisError as exc:
        raise RateLimitUnavailable() from exc


def _get_many(keys: list[str]) -> dict[str, int]:
    try:
        return caches["ratelimit"].get_many(keys)
    except RedisError as exc:
        raise RateLimitUnavailable() from exc

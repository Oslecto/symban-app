"""How many confirmation emails one person and one address may get (K156.3).

The counter is in the ``ratelimit`` cache, same as a failed password check.
When that cache cannot be reached the send is refused, so an outage does not
open an unlimited mail window. The hour starts at the first send and is not
extended by later ones.
"""

import logging

from django.core.cache import caches
from redis.exceptions import RedisError

from apps.accounts.domain.email_change import (
    CONFIRMATION_ADDRESS_MAX,
    CONFIRMATION_USER_MAX,
    CONFIRMATION_WINDOW,
    confirmation_sends_blocked,
)
from apps.accounts.domain.exceptions import ConfirmationQuotaExceeded

logger = logging.getLogger(__name__)


def _user_key(user_id: int) -> str:
    return f"accounts.email-confirm.user.{user_id}"


def _address_key(email: str) -> str:
    return f"accounts.email-confirm.address.{email.strip().lower()}"


def _count(key: str, ceiling: int) -> int:
    try:
        return int(caches["ratelimit"].get(key, 0) or 0)
    except RedisError:
        logger.warning("Confirmation quota unavailable; refusing the send.")
        return ceiling


def _incr(key: str) -> None:
    window = int(CONFIRMATION_WINDOW.total_seconds())
    cache = caches["ratelimit"]
    cache.add(key, 0, timeout=window)
    try:
        cache.incr(key)
    except ValueError:
        # The key expired between add and incr: this is its first hit.
        cache.set(key, 1, timeout=window)


def reserve(user_id: int, email: str) -> None:
    """Count one confirmation email. Raises ConfirmationQuotaExceeded when
    the person or the address is already at its hour, or the cache is down."""
    if confirmation_sends_blocked(
        _count(_user_key(user_id), CONFIRMATION_USER_MAX),
        _count(_address_key(email), CONFIRMATION_ADDRESS_MAX),
    ):
        raise ConfirmationQuotaExceeded()
    try:
        _incr(_user_key(user_id))
        _incr(_address_key(email))
    except RedisError:
        logger.warning("Confirmation quota unavailable; refusing the send.")
        raise ConfirmationQuotaExceeded() from None

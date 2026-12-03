"""Failed current-password checks on the account page (K156.3 email, K156.2 password).

Login (core.auth_backends.EmailBackend) has no attempt ceiling: a guess
costs one ``check_password``, and so does a check here. A signed-in session
must not be able to guess without a bound, so five failures in fifteen
minutes stop further checks. The counter is in the ``ratelimit`` cache. When
that cache cannot be reached the check is refused, so an outage does not
open an unlimited guessing window.
"""

import logging

from django.core.cache import caches
from redis.exceptions import RedisError

from apps.accounts.domain.email_change import (
    PASSWORD_ATTEMPT_LIMIT,
    PASSWORD_ATTEMPT_WINDOW,
    password_checks_blocked,
)

logger = logging.getLogger(__name__)


def _key(user_id: int) -> str:
    return f"accounts.password-attempts.{user_id}"


def _failures(user_id: int) -> int:
    try:
        return int(caches["ratelimit"].get(_key(user_id), 0) or 0)
    except RedisError:
        logger.warning("Password attempt counter unavailable; refusing the check.")
        return PASSWORD_ATTEMPT_LIMIT


def blocked(user_id: int) -> bool:
    return password_checks_blocked(_failures(user_id))


def record_failure(user_id: int) -> None:
    key = _key(user_id)
    window = int(PASSWORD_ATTEMPT_WINDOW.total_seconds())
    try:
        cache = caches["ratelimit"]
        cache.add(key, 0, timeout=window)
        try:
            cache.incr(key)
        except ValueError:
            # The key expired between add and incr: this is its first hit.
            cache.set(key, 1, timeout=window)
    except RedisError:
        logger.warning("Password attempt counter unavailable; the failure was not recorded.")


def clear(user_id: int) -> None:
    try:
        caches["ratelimit"].delete(_key(user_id))
    except RedisError:
        logger.warning("Password attempt counter unavailable; the counter was not cleared.")

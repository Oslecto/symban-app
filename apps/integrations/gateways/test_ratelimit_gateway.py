from datetime import UTC, datetime, timedelta
from unittest import mock

import pytest
from django.core.cache import caches
from django.test import override_settings

from apps.integrations.domain.exceptions import RateLimitUnavailable
from apps.integrations.domain.form_sending import BlockedReason, RateLimit
from apps.integrations.gateways import ratelimit_gateway

AT = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)
LIMIT = RateLimit(5, timedelta(minutes=10))
# Nothing listens on port 1: a Redis that cannot be reached, for real.
REDIS_DOWN = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    "ratelimit": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": "redis://127.0.0.1:1",
        "OPTIONS": {"socket_connect_timeout": 1, "socket_timeout": 1},
    },
}


@pytest.mark.integration
class TestHit:
    def test_counts_each_hit_in_its_window(self) -> None:
        counts = [ratelimit_gateway.hit(LIMIT, "k", AT + timedelta(seconds=i)) for i in range(3)]

        assert counts == [1, 2, 3]

    def test_a_new_window_starts_from_one(self) -> None:
        ratelimit_gateway.hit(LIMIT, "k", AT)

        assert ratelimit_gateway.hit(LIMIT, "k", AT + timedelta(minutes=10)) == 1

    def test_each_name_counts_alone(self) -> None:
        ratelimit_gateway.hit(LIMIT, "a", AT)

        assert ratelimit_gateway.hit(LIMIT, "b", AT) == 1

    def test_a_counter_expiring_between_add_and_incr_starts_again(self) -> None:
        # The race the cache cannot rule out: incr finds the key gone.
        cache = caches["ratelimit"]
        with mock.patch.object(cache, "incr", side_effect=ValueError):
            assert ratelimit_gateway.hit(LIMIT, "k", AT) == 1

        assert cache.get(LIMIT.bucket("k", AT)) == 1

    @override_settings(CACHES=REDIS_DOWN)
    def test_a_redis_that_cannot_be_reached_is_a_domain_error(self) -> None:
        with pytest.raises(RateLimitUnavailable):
            ratelimit_gateway.hit(LIMIT, "k", AT)


@pytest.mark.integration
class TestBlocked:
    def test_counts_by_reason_over_the_last_day(self) -> None:
        ratelimit_gateway.count_blocked("ig_a", BlockedReason.SPAM_CHECK, AT - timedelta(hours=23))
        ratelimit_gateway.count_blocked("ig_a", BlockedReason.SPAM_CHECK, AT)
        ratelimit_gateway.count_blocked("ig_a", BlockedReason.TOO_MANY, AT)
        ratelimit_gateway.count_blocked("ig_a", BlockedReason.TOO_MANY, AT - timedelta(hours=25))
        ratelimit_gateway.count_blocked("ig_b", BlockedReason.TOO_MANY, AT)

        assert ratelimit_gateway.blocked_since("ig_a", AT) == {
            BlockedReason.SPAM_CHECK: 2,
            BlockedReason.TOO_MANY: 1,
        }

    def test_none_blocked_is_zero(self) -> None:
        assert ratelimit_gateway.blocked_since("ig_a", AT) == {
            BlockedReason.SPAM_CHECK: 0,
            BlockedReason.TOO_MANY: 0,
        }

    @override_settings(CACHES=REDIS_DOWN)
    def test_a_redis_that_cannot_be_reached_is_a_domain_error(self) -> None:
        with pytest.raises(RateLimitUnavailable):
            ratelimit_gateway.count_blocked("ig_a", BlockedReason.TOO_MANY, AT)
        with pytest.raises(RateLimitUnavailable):
            ratelimit_gateway.blocked_since("ig_a", AT)

import pytest
from django.core.cache import caches
from redis.exceptions import RedisError

from apps.accounts.gateways import password_attempt_gateway


@pytest.fixture(autouse=True)
def _fresh() -> None:
    caches["ratelimit"].clear()


def _down(*_args: object, **_kwargs: object) -> None:
    raise RedisError("down")


@pytest.mark.unit
class TestPasswordAttemptGateway:
    def test_five_failures_block_until_cleared(self) -> None:
        for _ in range(4):
            password_attempt_gateway.record_failure(7)
        assert password_attempt_gateway.blocked(7) is False
        password_attempt_gateway.record_failure(7)
        assert password_attempt_gateway.blocked(7) is True
        password_attempt_gateway.clear(7)
        assert password_attempt_gateway.blocked(7) is False

    def test_a_counter_that_vanishes_mid_increment_counts_one(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache = caches["ratelimit"]

        def expired(_key: str) -> int:
            raise ValueError("expired")

        monkeypatch.setattr(cache, "incr", expired)

        password_attempt_gateway.record_failure(7)

        assert cache.get("accounts.password-attempts.7") == 1

    def test_an_unreachable_counter_refuses_the_check(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache = caches["ratelimit"]
        monkeypatch.setattr(cache, "get", _down)

        assert password_attempt_gateway.blocked(7) is True

    def test_an_unreachable_counter_does_not_raise_on_record_or_clear(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache = caches["ratelimit"]
        monkeypatch.setattr(cache, "add", _down)
        monkeypatch.setattr(cache, "delete", _down)

        password_attempt_gateway.record_failure(7)
        password_attempt_gateway.clear(7)

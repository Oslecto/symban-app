from datetime import UTC, datetime, timedelta

import pytest

from apps.workspaces.domain.signup import (
    EMAIL_DAY_LIMIT,
    EMAIL_HOUR_LIMIT,
    IP_LIMIT,
    SIGNUP_LINK_LIFETIME,
    email_bucket,
    expires_at,
    idempotency_key,
    ip_bucket,
    is_usable,
    username_for,
)

SECRET = "not-the-real-secret"  # pragma: allowlist secret
AT = datetime(2026, 11, 12, 10, 0, tzinfo=UTC)


@pytest.mark.unit
class TestLimits:
    def test_are_the_ones_the_design_approved(self) -> None:
        # K166 design (approval #148): 5 an hour per connection, 3 an hour
        # and 10 a day per address.
        assert (IP_LIMIT.limit, IP_LIMIT.window) == (5, timedelta(hours=1))
        assert (EMAIL_HOUR_LIMIT.limit, EMAIL_HOUR_LIMIT.window) == (3, timedelta(hours=1))
        assert (EMAIL_DAY_LIMIT.limit, EMAIL_DAY_LIMIT.window) == (10, timedelta(days=1))


@pytest.mark.unit
class TestBuckets:
    def test_never_carry_the_ip_or_the_email_in_clear(self) -> None:
        ip = ip_bucket(SECRET, "203.0.113.7")
        email = email_bucket(SECRET, "ana@example.com")

        assert "203.0.113.7" not in ip
        assert "ana@example.com" not in email
        assert "ana" not in email

    def test_depend_on_the_secret(self) -> None:
        assert ip_bucket(SECRET, "203.0.113.7") != ip_bucket("other", "203.0.113.7")
        assert email_bucket(SECRET, "ana@example.com") != email_bucket("other", "ana@example.com")

    def test_one_per_connection_and_per_address(self) -> None:
        assert ip_bucket(SECRET, "203.0.113.7") != ip_bucket(SECRET, "203.0.113.8")
        assert email_bucket(SECRET, "ana@example.com") != email_bucket(SECRET, "bia@example.com")
        assert ip_bucket(SECRET, "203.0.113.7") == ip_bucket(SECRET, "203.0.113.7")

    def test_an_ipv6_64_is_one_connection(self) -> None:
        assert ip_bucket(SECRET, "2001:db8::1") == ip_bucket(SECRET, "2001:db8::ffff")

    def test_hour_and_day_counters_of_one_address_are_apart(self) -> None:
        name = email_bucket(SECRET, "ana@example.com")

        assert EMAIL_HOUR_LIMIT.bucket(name, AT) != EMAIL_DAY_LIMIT.bucket(name, AT)


@pytest.mark.unit
class TestLink:
    def test_lasts_a_day(self) -> None:
        assert timedelta(hours=24) == SIGNUP_LINK_LIFETIME
        assert expires_at(AT) == AT + timedelta(hours=24)

    def test_is_usable_until_it_expires_or_is_used(self) -> None:
        expires = expires_at(AT)

        assert is_usable(expires, None, AT) is True
        assert is_usable(expires, None, expires - timedelta(seconds=1)) is True
        assert is_usable(expires, None, expires) is False
        assert is_usable(expires, AT, AT) is False

    def test_one_idempotency_key_per_row(self) -> None:
        assert idempotency_key(7) == "signup/7"


@pytest.mark.unit
class TestUsername:
    def test_is_the_email(self) -> None:
        assert username_for("ana@example.com", 7) == "ana@example.com"

    def test_a_long_email_gets_one_named_after_the_row(self) -> None:
        assert username_for("a" * 140 + "@example.com", 7) == "signup-7"
        assert username_for("a" * 138 + "@example.com", 7) == "a" * 138 + "@example.com"

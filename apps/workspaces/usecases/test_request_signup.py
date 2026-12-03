from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from unittest import mock

import pytest
from django.core.cache import caches
from django.test import override_settings
from django.utils.timezone import now
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.accounts.domain.exceptions import InvalidLoginEmail
from apps.integrations.domain.exceptions import SpamCheckFailed, SpamCheckUnavailable
from apps.integrations.gateways import captcha_gateway
from apps.workspaces._accept_helpers import a_user
from apps.workspaces._signup_helpers import all_signups, open_signup_settings, signup_jobs
from apps.workspaces.domain.exceptions import SignupClosed
from apps.workspaces.domain.invitations import hash_token
from apps.workspaces.domain.signup import (
    EMAIL_DAY_LIMIT,
    EMAIL_HOUR_LIMIT,
    IP_LIMIT,
    SIGNUP_LINK_LIFETIME,
    SignupRequest,
)
from apps.workspaces.usecases import request_signup

IP = "203.0.113.7"
REDIS_DOWN = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    "ratelimit": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": "redis://127.0.0.1:1",
        "OPTIONS": {"socket_connect_timeout": 1, "socket_timeout": 1},
    },
}


@pytest.fixture(autouse=True)
def _signup_on(db: None, settings: Any) -> Iterator[None]:
    open_signup_settings(settings)
    caches["ratelimit"].clear()
    yield
    caches["ratelimit"].clear()


@pytest.fixture
def captcha() -> Iterator[mock.Mock]:
    """Cloudflare's siteverify is a third party: faked at its gateway
    (CLAUDE.md, "Mock policy"); it passes unless a test says otherwise."""
    with mock.patch.object(captcha_gateway, "verify", autospec=True) as verify:
        yield verify


def _request(email: str = "ana@example.com", ip: str = IP) -> SignupRequest:
    return SignupRequest(email=email, captcha="cf-token", client_ip=ip, hostname="symban.example")


def _ask(
    capture: DjangoCaptureOnCommitCallbacks, request: SignupRequest | None = None
) -> tuple[int, int]:
    """Run one request; (rows written, jobs queued) by it."""
    before = len(all_signups())
    with capture() as callbacks:
        request_signup.execute(request or _request())
    return len(all_signups()) - before, signup_jobs(callbacks)


@pytest.mark.integration
class TestRequestSignup:
    def test_stores_the_normalised_email_and_queues_its_email(
        self, captcha: mock.Mock, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        before = now()

        with django_capture_on_commit_callbacks() as callbacks:
            request_signup.execute(_request(" Ana@Example.com "))

        [row] = all_signups()
        assert row.email == "ana@example.com"
        assert (row.sent_at, row.used_at) == (None, None)
        assert before + SIGNUP_LINK_LIFETIME <= row.expires_at <= now() + SIGNUP_LINK_LIFETIME
        assert len(row.token_hash) == 64 and row.token_hash != hash_token(row.token_salt)
        assert signup_jobs(callbacks) == 1
        captcha.assert_called_once_with("cf-token", IP, "symban.example", action="signup")

    def test_keeps_the_visitors_device_for_signup_completed(self, captcha: mock.Mock) -> None:
        # K208: the emailed link often opens in another browser (a mail
        # app's), which has no device cookie.
        device_id = "0b6c1c0e-6d0c-4a8f-9a59-0f2f7d1c2b3a"

        request_signup.execute(
            SignupRequest(
                email="ana@example.com",
                captcha="cf-token",
                client_ip=IP,
                hostname="symban.example",
                device_id=device_id,
            )
        )
        request_signup.execute(_request("bia@example.com"))

        assert [row.device_id for row in all_signups()] == [device_id, ""]

    def test_an_email_with_an_account_gets_the_same_work(
        self, captcha: mock.Mock, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        # No enumeration: one row and one job either way; the worker decides
        # what the email says.
        a_user(email="ana@example.com")

        assert _ask(django_capture_on_commit_callbacks) == (1, 1)
        assert _ask(django_capture_on_commit_callbacks, _request("bia@example.com")) == (1, 1)

    def test_an_invalid_email_is_refused_before_the_spam_check(self, captcha: mock.Mock) -> None:
        with pytest.raises(InvalidLoginEmail):
            request_signup.execute(_request("not-an-email"))

        captcha.assert_not_called()
        assert all_signups() == []

    @pytest.mark.parametrize("refusal", [SpamCheckFailed, SpamCheckUnavailable])
    def test_a_failed_spam_check_writes_nothing_and_counts_nothing(
        self, captcha: mock.Mock, refusal: type[Exception]
    ) -> None:
        captcha.side_effect = refusal()

        with pytest.raises(refusal):
            request_signup.execute(_request())

        assert all_signups() == []
        captcha.side_effect = None
        for _ in range(EMAIL_HOUR_LIMIT.limit):
            request_signup.execute(_request())
        assert len(all_signups()) == EMAIL_HOUR_LIMIT.limit

    def test_one_connection_gets_five_an_hour(
        self, captcha: mock.Mock, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        for n in range(IP_LIMIT.limit):
            request_signup.execute(_request(f"person{n}@example.com"))

        assert _ask(django_capture_on_commit_callbacks, _request("late@example.com")) == (0, 0)
        assert len(all_signups()) == IP_LIMIT.limit

    def test_one_ipv6_machine_is_one_connection(self, captcha: mock.Mock) -> None:
        for n in range(IP_LIMIT.limit + 1):
            request_signup.execute(_request(f"person{n}@example.com", ip=f"2001:db8::{n + 1:x}"))

        assert len(all_signups()) == IP_LIMIT.limit

    def test_one_address_gets_three_an_hour_from_any_connection(
        self, captcha: mock.Mock, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        for n in range(EMAIL_HOUR_LIMIT.limit):
            request_signup.execute(_request(ip=f"203.0.113.{n + 10}"))

        assert _ask(django_capture_on_commit_callbacks, _request(ip="198.51.100.1")) == (0, 0)
        assert _ask(django_capture_on_commit_callbacks, _request("bia@example.com")) == (1, 1)

    def test_one_address_gets_ten_a_day(self, captcha: mock.Mock) -> None:
        # Slide the hour without mocking the clock: each request lands in a
        # different hour of the same day.
        start = now().replace(hour=0, minute=30)
        for n in range(EMAIL_DAY_LIMIT.limit + 1):
            at = start + timedelta(hours=n)
            with mock.patch("apps.workspaces.usecases.request_signup.now", return_value=at):
                request_signup.execute(_request(ip=f"203.0.113.{n + 10}"))

        assert len(all_signups()) == EMAIL_DAY_LIMIT.limit

    def test_never_puts_the_ip_or_the_email_in_a_counter(self, captcha: mock.Mock) -> None:
        request_signup.execute(_request())

        keys = list(caches["ratelimit"]._cache)  # type: ignore[attr-defined] # LocMemCache's own store
        assert len(keys) == 3
        assert not any(IP in key or "ana" in key for key in keys)

    @override_settings(CACHES=REDIS_DOWN)
    def test_without_redis_nothing_is_sent(
        self,
        captcha: mock.Mock,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        assert _ask(django_capture_on_commit_callbacks) == (0, 0)
        assert "Redis unreachable" in caplog.text
        assert IP not in caplog.text and "ana@example.com" not in caplog.text

    def test_refused_while_switched_off(self, captcha: mock.Mock, settings: Any) -> None:
        settings.SIGNUP_ENABLED = False

        with pytest.raises(SignupClosed):
            request_signup.execute(_request())

        captcha.assert_not_called()
        assert all_signups() == []

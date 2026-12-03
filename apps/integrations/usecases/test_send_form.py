import contextlib
from collections.abc import Callable, Iterator
from dataclasses import replace
from unittest import mock

import pytest
from django.core.cache import caches
from django.test import override_settings
from django.utils.timezone import now
from django_q.models import OrmQ
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.integrations.domain.exceptions import (
    FormClosed,
    FormFromAnotherSite,
    FormNotFound,
    FormNotReady,
    FormPageExpired,
    FormRefused,
    FormTooLarge,
    InvalidFormAnswers,
    SpamCheckFailed,
    SpamCheckUnavailable,
    TooManySendings,
)
from apps.integrations.domain.form_sending import (
    FORM_LIMIT,
    MAX_FORM_BODY_BYTES,
    SENDER_LIMIT,
    BlockedReason,
    FormPost,
    FormSending,
    FormSent,
)
from apps.integrations.domain.public_form import DEFAULT_FORM, form_json, parse_form
from apps.integrations.factories import (
    FormIntegrationFactory,
    IntegrationDeliveryFactory,
    IntegrationFactory,
)
from apps.integrations.gateways import captcha_gateway, form_token_gateway, ratelimit_gateway
from apps.integrations.models import Integration, IntegrationDelivery
from apps.integrations.usecases import apply_delivery, send_form
from apps.tasks.models import Task

IP = "203.0.113.7"
VALUES = {
    "subject": "Access to the finance dashboard",
    "details": "I joined the finance team. **Please** see ![x](https://evil.example/p.png)",
    "email": "ana@example.com",
    "extra-0": "Access or account",
}
REDIS_DOWN = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    "ratelimit": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": "redis://127.0.0.1:1",
        "OPTIONS": {"socket_connect_timeout": 1, "socket_timeout": 1},
    },
}


@pytest.fixture
def captcha() -> Iterator[mock.Mock]:
    """Cloudflare's siteverify is a third party: faked at its gateway
    (CLAUDE.md, "Mock policy"); it passes unless a test says otherwise."""
    with mock.patch.object(captcha_gateway, "verify", autospec=True) as verify:
        yield verify


def _sending(
    integration: Integration,
    *,
    token: str | None = None,
    values: dict[str, str] | None = None,
    captcha_token: str = "turnstile-token",
    ip: str = IP,
    origin: str | None = "https://symban.app",
    content_length: int | None = 600,
    read: Callable[[], FormPost] | None = None,
) -> FormSending:
    post = FormPost(
        token=form_token_gateway.issue(integration.public_id) if token is None else token,
        captcha=captcha_token,
        values=VALUES if values is None else values,
    )
    return FormSending(
        origin=origin,
        own_origin="https://symban.app",
        hostname="symban.app",
        client_ip=ip,
        content_length=content_length,
        read=read or (lambda: post),
    )


def _send(integration: Integration, sending: FormSending | None = None) -> FormSent:
    return send_form.execute(integration.public_id, sending or _sending(integration))


def _rows(integration: Integration) -> list[tuple[str, int]]:
    return list(
        IntegrationDelivery.objects.filter(integration=integration).values_list("status", "replays")
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestSent:
    def test_a_good_sending_becomes_a_task_in_triage_with_no_agent(
        self,
        captcha: mock.Mock,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        integration = FormIntegrationFactory.create()

        with django_capture_on_commit_callbacks(execute=True):
            outcome = _send(integration)

        assert outcome is FormSent.SENT
        captcha.assert_called_once_with("turnstile-token", IP, "symban.app")
        [delivery] = IntegrationDelivery.objects.filter(integration=integration)
        assert (delivery.status, delivery.key.startswith("sha256:")) == ("received", True)
        assert OrmQ.objects.count() == 1
        apply_delivery.execute(delivery.pk)
        task = Task.objects.get()
        assert (task.title, task.column_id) == (
            "Access to the finance dashboard",
            integration.column_id,
        )
        assert task.description == (
            "I joined the finance team\\. \\*\\*Please\\*\\* see "
            "\\!\\[x\\]\\(https://evil\\.example/p\\.png\\)\n\n"
            "What is it about?: Access or account\n\n"
            "From: ana@example\\.com"
        )
        assert list(task.assignees.all()) == []

    def test_repeats_go_to_one_task_when_the_form_groups_them(self, captcha: mock.Mock) -> None:
        form = parse_form({**form_json(DEFAULT_FORM), "group_repeats": True})
        integration = FormIntegrationFactory.create(form=form_json(form))

        _send(integration)
        _send(integration)

        groups = IntegrationDelivery.objects.filter(integration=integration).values_list(
            "extracted__group", flat=True
        )
        assert len(set(groups)) == 1 and next(iter(groups))


@pytest.mark.integration
@pytest.mark.django_db
class TestReplay:
    def test_replay_the_same_page_sent_twice_is_one_delivery(
        self,
        captcha: mock.Mock,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        integration = FormIntegrationFactory.create()
        sending = _sending(integration)

        with django_capture_on_commit_callbacks(execute=True) as callbacks:
            first = _send(integration, sending)
            second = _send(integration, sending)
            third = _send(integration, sending)

        assert (first, second, third) == (FormSent.SENT, FormSent.DUPLICATE, FormSent.DUPLICATE)
        assert _rows(integration) == [("received", 2)]
        assert len(callbacks) == 1
        # The Turnstile token is single-use: a replay must not ask again.
        assert captcha.call_count == 1

    def test_replay_after_the_worker_ran_is_still_one_task(
        self, captcha: mock.Mock, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        integration = FormIntegrationFactory.create()
        sending = _sending(integration)
        with django_capture_on_commit_callbacks(execute=True):
            _send(integration, sending)
        apply_delivery.execute(IntegrationDelivery.objects.get().pk)

        assert _send(integration, sending) is FormSent.DUPLICATE

        assert Task.objects.count() == 1

    def test_replay_racing_past_the_check_is_one_delivery(self, captcha: mock.Mock) -> None:
        # Two clicks both past has_key: the unique key decides.
        integration = FormIntegrationFactory.create()
        sending = _sending(integration)
        with mock.patch("apps.integrations.gateways.delivery_gateway.has_key", return_value=False):
            outcomes = (_send(integration, sending), _send(integration, sending))

        assert outcomes == (FormSent.SENT, FormSent.DUPLICATE)
        assert _rows(integration) == [("received", 1)]

    def test_two_pages_are_two_deliveries(self, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()

        _send(integration)
        _send(integration)

        assert _rows(integration) == [("received", 0), ("received", 0)]


@pytest.mark.integration
@pytest.mark.django_db
class TestRefusedAtTheDoor:
    def test_an_unknown_link(self, captcha: mock.Mock) -> None:
        with pytest.raises(FormNotFound):
            send_form.execute("ig_nothing", _sending(FormIntegrationFactory.build()))

    def test_a_webhook_integration(self, captcha: mock.Mock) -> None:
        integration = IntegrationFactory.create()

        with pytest.raises(FormNotFound):
            _send(integration)

    def test_a_form_switched_off(self, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create(enabled=False)

        with pytest.raises(FormClosed):
            _send(integration)

        assert _rows(integration) == []

    @override_settings(TURNSTILE_SITE_KEY="")
    def test_without_the_spam_check(self, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()

        with pytest.raises(FormNotReady):
            _send(integration)

        assert _rows(integration) == []
        captcha.assert_not_called()

    def test_a_body_declared_too_large_is_never_read(self, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()
        read = mock.Mock()

        with pytest.raises(FormTooLarge):
            _send(
                integration,
                _sending(integration, content_length=MAX_FORM_BODY_BYTES + 1, read=read),
            )

        read.assert_not_called()
        assert _rows(integration) == []

    @pytest.mark.parametrize("origin", ["https://evil.example", "null"])
    def test_a_post_from_another_site(self, captcha: mock.Mock, origin: str) -> None:
        integration = FormIntegrationFactory.create()

        with pytest.raises(FormFromAnotherSite):
            _send(integration, _sending(integration, origin=origin))

        assert _rows(integration) == []
        captcha.assert_not_called()

    def test_a_post_with_no_origin_still_needs_the_spam_check(self, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()

        assert _send(integration, _sending(integration, origin=None)) is FormSent.SENT
        captcha.assert_called_once()


@pytest.mark.integration
@pytest.mark.django_db
class TestPageToken:
    @pytest.mark.parametrize("token", ["", "forged"])
    def test_a_token_we_did_not_sign(self, captcha: mock.Mock, token: str) -> None:
        integration = FormIntegrationFactory.create()

        with pytest.raises(FormPageExpired):
            _send(integration, _sending(integration, token=token))

        assert _rows(integration) == []
        captcha.assert_not_called()

    def test_another_forms_token(self, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()
        other = FormIntegrationFactory.create()

        with pytest.raises(FormPageExpired):
            _send(
                integration, _sending(integration, token=form_token_gateway.issue(other.public_id))
            )


@pytest.mark.integration
@pytest.mark.django_db
class TestAnswers:
    def test_wrong_answers_name_each_field_and_skip_the_spam_check(
        self, captcha: mock.Mock
    ) -> None:
        integration = FormIntegrationFactory.create()

        with pytest.raises(InvalidFormAnswers) as refused:
            _send(
                integration,
                _sending(integration, values={"subject": "", "email": "not-an-email"}),
            )

        assert refused.value.errors == {
            "subject": "This field is required.",
            "email": "Enter an email address like name@example.com.",
        }
        assert _rows(integration) == []
        captcha.assert_not_called()


@pytest.mark.integration
@pytest.mark.django_db
class TestSpamCheck:
    def test_a_failed_check_records_nothing_but_the_counter(self, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()
        captcha.side_effect = SpamCheckFailed()

        with pytest.raises(SpamCheckFailed):
            _send(integration)

        assert _rows(integration) == []
        assert OrmQ.objects.count() == 0
        blocked = ratelimit_gateway.blocked_since(integration.public_id, now())
        assert blocked == {BlockedReason.SPAM_CHECK: 1, BlockedReason.TOO_MANY: 0}

    def test_cloudflare_out_of_reach_records_nothing(self, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()
        captcha.side_effect = SpamCheckUnavailable()

        with pytest.raises(SpamCheckUnavailable):
            _send(integration)

        assert _rows(integration) == []


@pytest.mark.integration
@pytest.mark.django_db
class TestRateLimit:
    def test_a_connection_sends_five_in_ten_minutes(self, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()
        for _ in range(SENDER_LIMIT.limit):
            _send(integration)

        with pytest.raises(TooManySendings):
            _send(integration)

        assert len(_rows(integration)) == SENDER_LIMIT.limit
        assert captcha.call_count == SENDER_LIMIT.limit
        blocked = ratelimit_gateway.blocked_since(integration.public_id, now())
        assert blocked[BlockedReason.TOO_MANY] == 1

    def test_another_connection_still_sends(self, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()
        for _ in range(SENDER_LIMIT.limit):
            _send(integration)

        assert _send(integration, _sending(integration, ip="198.51.100.9")) is FormSent.SENT

    def test_refusals_count_too(self, captcha: mock.Mock) -> None:
        # Checked before the spam check: a flood never reaches Cloudflare.
        integration = FormIntegrationFactory.create()
        captcha.side_effect = SpamCheckFailed()
        for _ in range(SENDER_LIMIT.limit):
            with pytest.raises(SpamCheckFailed):
                _send(integration)

        with pytest.raises(TooManySendings):
            _send(integration)

        assert captcha.call_count == SENDER_LIMIT.limit

    def test_a_form_takes_a_hundred_an_hour_from_anyone(self, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()
        ips = [f"198.51.100.{n}" for n in range(FORM_LIMIT.limit)]
        for ip in ips:
            _send(integration, _sending(integration, ip=ip, values={**VALUES, "subject": ip}))

        with pytest.raises(TooManySendings):
            _send(integration, _sending(integration, ip="192.0.2.1"))

        assert len(_rows(integration)) == FORM_LIMIT.limit

    def test_junk_from_many_connections_never_closes_the_form(self, captcha: mock.Mock) -> None:
        # Review #228: the form's cap counts only sendings that passed the
        # spam check, so no amount of junk from distinct IPs (or one IPv6
        # machine) can turn real people away.
        integration = FormIntegrationFactory.create()
        captcha.side_effect = SpamCheckFailed()
        for n in range(FORM_LIMIT.limit + 20):
            ip = f"10.{n // 250}.{n % 250}.1"
            with contextlib.suppress(FormPageExpired):
                _send(integration, _sending(integration, token="junk", ip=ip))
            with contextlib.suppress(SpamCheckFailed):
                _send(integration, _sending(integration, ip=ip))
        captcha.side_effect = None

        assert _send(integration, _sending(integration, ip="192.0.2.1")) is FormSent.SENT

    def test_one_ipv6_machine_is_one_sender(self, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()
        for n in range(SENDER_LIMIT.limit):
            _send(integration, _sending(integration, ip=f"2001:db8::{n + 1:x}"))

        with pytest.raises(TooManySendings):
            _send(integration, _sending(integration, ip="2001:db8::ffff"))

    def test_the_ip_is_never_in_a_counter(self, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()

        _send(integration)

        keys = list(caches["ratelimit"]._cache)  # type: ignore[attr-defined] # LocMemCache's own store
        assert keys and not any(IP in key for key in keys)

    @override_settings(CACHES=REDIS_DOWN)
    def test_without_redis_the_form_still_caps_at_a_hundred_an_hour(
        self, captcha: mock.Mock, caplog: pytest.LogCaptureFixture
    ) -> None:
        integration = FormIntegrationFactory.create()
        IntegrationDeliveryFactory.create_batch(FORM_LIMIT.limit - 1, integration=integration)

        assert _send(integration) is FormSent.SENT
        with pytest.raises(TooManySendings):
            _send(integration)

        assert "rate limit" in caplog.text.lower()
        assert IP not in caplog.text


@pytest.mark.integration
@pytest.mark.django_db
class TestNothingPersonalInLogs:
    @pytest.mark.parametrize(
        "error",
        [None, SpamCheckFailed(), SpamCheckUnavailable(), FormPageExpired()],
    )
    def test_no_ip_or_email_reaches_a_log(
        self, captcha: mock.Mock, caplog: pytest.LogCaptureFixture, error: FormRefused | None
    ) -> None:
        integration = FormIntegrationFactory.create()
        captcha.side_effect = error
        sending = _sending(integration)
        if isinstance(error, FormPageExpired):
            sending = replace(sending, read=lambda: FormPost("bad", "t", VALUES))
        caplog.set_level("DEBUG")

        with contextlib.suppress(FormRefused):
            _send(integration, sending)

        for text in (IP, "ana@example.com", "finance"):
            assert text not in caplog.text

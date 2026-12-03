from datetime import timedelta

import pytest
from django.core import mail
from django.core.cache import caches
from django.test import override_settings
from django.utils.timezone import now

from apps.accounts._email_change_helpers import PASSWORD, a_person, token_in
from apps.accounts.domain.email_change import (
    CONFIRMATION_ADDRESS_MAX,
    CONFIRMATION_USER_MAX,
    hash_token,
)
from apps.accounts.domain.exceptions import (
    BlankCurrentPassword,
    ConfirmationQuotaExceeded,
    CurrentPasswordIncorrect,
    EmailAddressUnavailable,
    EmailNotConfigured,
    EmailNotSent,
    EmailUnchanged,
    InvalidLoginEmail,
    PasswordAttemptsExceeded,
)
from apps.accounts.gateways import email_gateway
from apps.accounts.models import PendingEmailChange
from apps.accounts.usecases import cancel_email_change, request_email_change

NEW = "bia@example.com"


@pytest.fixture(autouse=True)
def _fresh_attempts() -> None:
    caches["ratelimit"].clear()


@pytest.mark.integration
@pytest.mark.django_db
class TestRequestEmailChange:
    def test_stores_a_hashed_single_use_token_and_mails_only_the_new_address(self) -> None:
        person = a_person()

        result = request_email_change.execute(person.pk, "  Bia@Example.COM ", PASSWORD)

        person.refresh_from_db()
        row = PendingEmailChange.objects.get(user=person)
        [message] = mail.outbox
        token = token_in(message)
        assert result.email == NEW and result.sent is True
        assert person.email == "ana@example.com"
        assert person.check_password(PASSWORD) is True
        assert row.new_email == NEW
        assert row.token_hash == hash_token(token)
        assert token not in row.token_hash
        assert row.expires_at > now()
        assert message.to == [NEW]
        assert message.subject == "Confirm your new Symban email"
        assert NEW in message.body and "ana@example.com" not in message.to
        assert message.extra_headers["Resend-Idempotency-Key"] == (
            f"email-change-confirm/{row.pk}/{row.token_hash}"
        )
        html = str(message.alternatives[0][0])  # type: ignore[attr-defined]  # EmailMultiAlternatives
        assert token in html

    def test_a_second_request_keeps_the_pending_change_and_sends_nothing(self) -> None:
        person = a_person()
        request_email_change.execute(person.pk, NEW, PASSWORD)
        mail.outbox.clear()

        result = request_email_change.execute(person.pk, "other@example.com", PASSWORD)

        assert result == request_email_change.execute(person.pk, "other@example.com", PASSWORD)
        assert result.email == NEW and result.sent is False
        assert PendingEmailChange.objects.get(user=person).new_email == NEW
        assert mail.outbox == []

    def test_blank_is_refused_before_the_password(self) -> None:
        person = a_person()

        with pytest.raises(InvalidLoginEmail, match="Enter the new email"):
            request_email_change.execute(person.pk, "  ", "wrong")

        assert PendingEmailChange.objects.count() == 0

    def test_a_malformed_address_is_refused_before_the_password(self) -> None:
        person = a_person()

        with pytest.raises(InvalidLoginEmail, match="Enter a valid email address"):
            request_email_change.execute(person.pk, "not-an-email", "wrong")

    def test_the_current_address_is_refused_before_the_password(self) -> None:
        person = a_person()

        with pytest.raises(EmailUnchanged, match="This is already your email"):
            request_email_change.execute(person.pk, "ANA@example.com", "wrong")

        assert PendingEmailChange.objects.count() == 0

    def test_an_empty_password_is_refused(self) -> None:
        person = a_person()

        with pytest.raises(BlankCurrentPassword, match="Enter your current password"):
            request_email_change.execute(person.pk, NEW, "")

    def test_a_wrong_password_does_not_say_the_address_is_unavailable(self) -> None:
        person = a_person()
        a_person(email=NEW)

        with pytest.raises(CurrentPasswordIncorrect, match="Your current password is incorrect"):
            request_email_change.execute(person.pk, NEW, "nope")

        assert PendingEmailChange.objects.count() == 0

    def test_five_wrong_passwords_then_stop_the_checks(self) -> None:
        person = a_person()

        for _ in range(5):
            with pytest.raises(CurrentPasswordIncorrect):
                request_email_change.execute(person.pk, NEW, "nope")
        with pytest.raises(PasswordAttemptsExceeded, match="Too many attempts"):
            request_email_change.execute(person.pk, NEW, PASSWORD)

        assert person.email == "ana@example.com"
        assert PendingEmailChange.objects.count() == 0

    def test_a_correct_password_clears_the_failed_attempts(self) -> None:
        person = a_person()
        for _ in range(4):
            with pytest.raises(CurrentPasswordIncorrect):
                request_email_change.execute(person.pk, NEW, "nope")

        request_email_change.execute(person.pk, NEW, PASSWORD)
        PendingEmailChange.objects.all().delete()
        for _ in range(4):
            with pytest.raises(CurrentPasswordIncorrect):
                request_email_change.execute(person.pk, "cia@example.com", "nope")

    def test_an_address_someone_else_signs_in_with_is_refused_after_the_password(self) -> None:
        person = a_person()
        a_person(email="BIA@example.com")

        with pytest.raises(EmailAddressUnavailable, match="can't be used"):
            request_email_change.execute(person.pk, NEW, PASSWORD)

        assert "already taken" not in str(EmailAddressUnavailable())
        assert PendingEmailChange.objects.count() == 0

    @override_settings(PUBLIC_BASE_URL="")
    def test_nothing_is_stored_when_email_cannot_be_sent(self) -> None:
        person = a_person()

        with pytest.raises(EmailNotConfigured):
            request_email_change.execute(person.pk, NEW, PASSWORD)

        assert PendingEmailChange.objects.count() == 0

    def test_a_failed_send_removes_the_pending_change(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        person = a_person()

        def boom(email: object, *, idempotency_key: str) -> None:
            raise EmailNotSent()

        monkeypatch.setattr(email_gateway, "send", boom)

        with pytest.raises(EmailNotSent):
            request_email_change.execute(person.pk, NEW, PASSWORD)

        person.refresh_from_db()
        assert person.email == "ana@example.com"
        assert PendingEmailChange.objects.count() == 0

    def test_the_address_becoming_current_inside_the_lock_stores_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        person = a_person()
        seen = {"calls": 0}

        def current_email(user_id: int) -> str:
            seen["calls"] += 1
            if seen["calls"] == 1:
                return "ana@example.com"
            return NEW

        monkeypatch.setattr(
            "apps.accounts.usecases.request_email_change.email_change_gateway.current_email",
            current_email,
        )

        with pytest.raises(EmailUnchanged):
            request_email_change.execute(person.pk, NEW, PASSWORD)

        assert PendingEmailChange.objects.count() == 0
        assert seen["calls"] == 2

    def test_request_and_cancel_stop_at_the_address_quota(self) -> None:
        person = a_person()

        for _ in range(CONFIRMATION_ADDRESS_MAX):
            request_email_change.execute(person.pk, NEW, PASSWORD)
            assert cancel_email_change.execute(person.pk) == NEW

        with pytest.raises(ConfirmationQuotaExceeded, match="Too many confirmation emails"):
            request_email_change.execute(person.pk, NEW, PASSWORD)

        assert len(mail.outbox) == CONFIRMATION_ADDRESS_MAX
        assert PendingEmailChange.objects.count() == 0

    def test_different_addresses_stop_at_the_person_quota(self) -> None:
        person = a_person()

        for index in range(CONFIRMATION_USER_MAX):
            request_email_change.execute(person.pk, f"n{index}@example.com", PASSWORD)
            cancel_email_change.execute(person.pk)

        with pytest.raises(ConfirmationQuotaExceeded):
            request_email_change.execute(person.pk, "extra@example.com", PASSWORD)

        assert len(mail.outbox) == CONFIRMATION_USER_MAX
        assert PendingEmailChange.objects.count() == 0

    def test_a_dead_quota_write_sends_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        person = a_person()

        def down(*_args: object, **_kwargs: object) -> int:
            from redis.exceptions import RedisError

            raise RedisError("down")

        monkeypatch.setattr(caches["ratelimit"], "incr", down)

        with pytest.raises(ConfirmationQuotaExceeded):
            request_email_change.execute(person.pk, NEW, PASSWORD)

        assert mail.outbox == []
        assert PendingEmailChange.objects.count() == 0

    def test_a_dead_quota_cache_sends_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        person = a_person()

        real_get = caches["ratelimit"].get

        def down(key: str, default: object = None) -> object:
            from redis.exceptions import RedisError

            if "email-confirm" in key:
                raise RedisError("down")
            return real_get(key, default)

        monkeypatch.setattr(caches["ratelimit"], "get", down)

        with pytest.raises(ConfirmationQuotaExceeded):
            request_email_change.execute(person.pk, NEW, PASSWORD)

        assert mail.outbox == []
        assert PendingEmailChange.objects.count() == 0

    def test_replay_of_the_same_request_does_not_send_a_second_link(self) -> None:
        person = a_person()
        before = now() - timedelta(seconds=1)

        request_email_change.execute(person.pk, NEW, PASSWORD)
        request_email_change.execute(person.pk, NEW, PASSWORD)

        assert len(mail.outbox) == 1
        assert PendingEmailChange.objects.get().created_at >= before

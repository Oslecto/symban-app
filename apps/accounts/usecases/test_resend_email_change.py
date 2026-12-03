import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import caches
from django.test import override_settings

from apps.accounts._email_change_helpers import PASSWORD, a_person, token_in
from apps.accounts.domain.email_change import CONFIRMATION_ADDRESS_MAX, hash_token
from apps.accounts.domain.exceptions import (
    ConfirmationQuotaExceeded,
    ConfirmLinkUnusable,
    EmailNotConfigured,
    EmailNotSent,
    NoPendingEmailChange,
)
from apps.accounts.gateways import email_gateway
from apps.accounts.models import PendingEmailChange
from apps.accounts.usecases import confirm_email_change, request_email_change, resend_email_change

NEW = "bia@example.com"


def _pending(email: str = NEW) -> tuple[User, str]:
    person = a_person()
    request_email_change.execute(person.pk, email, PASSWORD)
    token = token_in(mail.outbox[-1])
    mail.outbox.clear()
    return person, token


@pytest.mark.integration
@pytest.mark.django_db
class TestResendEmailChange:
    def test_sends_a_new_link_and_retires_the_previous_one(self) -> None:
        person, old = _pending()

        sent = resend_email_change.execute(person.pk)

        row = PendingEmailChange.objects.get()
        new = token_in(mail.outbox[0])
        assert sent == NEW
        assert row.token_hash == hash_token(new)
        assert hash_token(old) != row.token_hash
        with pytest.raises(ConfirmLinkUnusable):
            confirm_email_change.execute(old)
        assert confirm_email_change.execute(new) == NEW

    def test_a_change_that_vanishes_after_the_quota_check_sends_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        person, old = _pending()

        def gone(user_id: int, token_hash: str, sent_at: object) -> None:
            return None

        monkeypatch.setattr(
            "apps.accounts.usecases.resend_email_change.email_change_gateway.replace_token",
            gone,
        )

        with pytest.raises(NoPendingEmailChange):
            resend_email_change.execute(person.pk)

        assert PendingEmailChange.objects.get().token_hash == hash_token(old)
        assert mail.outbox == []

    def test_nothing_pending_sends_nothing(self) -> None:
        person = a_person()

        with pytest.raises(NoPendingEmailChange):
            resend_email_change.execute(person.pk)

        assert mail.outbox == []

    def test_does_not_rotate_the_link_when_email_cannot_be_sent(self) -> None:
        person, old = _pending()
        previous = PendingEmailChange.objects.get().token_hash

        with override_settings(PUBLIC_BASE_URL=""), pytest.raises(EmailNotConfigured):
            resend_email_change.execute(person.pk)

        assert PendingEmailChange.objects.get().token_hash == previous
        assert hash_token(old) == previous

    def test_resend_stops_at_the_address_quota_and_keeps_the_link(self) -> None:
        person, _old = _pending()
        for _ in range(CONFIRMATION_ADDRESS_MAX - 1):
            resend_email_change.execute(person.pk)
        kept = PendingEmailChange.objects.get().token_hash

        with pytest.raises(ConfirmationQuotaExceeded, match="Too many confirmation emails"):
            resend_email_change.execute(person.pk)

        assert PendingEmailChange.objects.get().token_hash == kept
        assert len(mail.outbox) == CONFIRMATION_ADDRESS_MAX - 1

    def test_a_dead_quota_cache_does_not_resend(self, monkeypatch: pytest.MonkeyPatch) -> None:
        person, old = _pending()

        real_get = caches["ratelimit"].get

        def down(key: str, default: object = None) -> object:
            from redis.exceptions import RedisError

            if "email-confirm" in key:
                raise RedisError("down")
            return real_get(key, default)

        monkeypatch.setattr(caches["ratelimit"], "get", down)

        with pytest.raises(ConfirmationQuotaExceeded):
            resend_email_change.execute(person.pk)

        assert PendingEmailChange.objects.get().token_hash == hash_token(old)
        assert mail.outbox == []

    def test_a_failed_send_puts_the_old_link_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        person, old = _pending()

        def boom(email: object, *, idempotency_key: str) -> None:
            raise EmailNotSent()

        monkeypatch.setattr(email_gateway, "send", boom)

        with pytest.raises(EmailNotSent):
            resend_email_change.execute(person.pk)

        assert PendingEmailChange.objects.get().token_hash == hash_token(old)

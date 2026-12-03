import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.utils.timezone import now

from apps.accounts._email_change_helpers import PASSWORD, a_person, token_in
from apps.accounts.domain.email_change import hash_token
from apps.accounts.domain.exceptions import ConfirmLinkUnusable, EmailNotSent
from apps.accounts.gateways import email_change_gateway, email_gateway
from apps.accounts.models import PendingEmailChange
from apps.accounts.usecases import confirm_email_change, request_email_change

NEW = "bia@example.com"


def _request() -> tuple[User, str]:
    person = a_person()
    request_email_change.execute(person.pk, NEW, PASSWORD)
    token = token_in(mail.outbox[-1])
    mail.outbox.clear()
    return person, token


@pytest.mark.integration
@pytest.mark.django_db
class TestConfirmEmailChange:
    def test_sets_the_login_email_and_notifies_the_old_address_once(self) -> None:
        person, token = _request()

        assert confirm_email_change.execute(token) == NEW
        with pytest.raises(ConfirmLinkUnusable):
            confirm_email_change.execute(token)

        person.refresh_from_db()
        assert person.email == NEW
        assert person.check_password(PASSWORD) is True
        assert PendingEmailChange.objects.count() == 0
        [notice] = mail.outbox
        assert notice.to == ["ana@example.com"]
        assert notice.subject == "Your Symban sign-in email was changed"
        assert NEW in notice.body
        assert token not in notice.body and "http" not in notice.body
        assert notice.extra_headers["Resend-Idempotency-Key"].startswith("email-change-notice/")

    def test_an_unknown_token_changes_nothing(self) -> None:
        person, _token = _request()

        with pytest.raises(ConfirmLinkUnusable):
            confirm_email_change.execute("not-a-real-token")

        person.refresh_from_db()
        assert person.email == "ana@example.com"
        assert PendingEmailChange.objects.count() == 1
        assert mail.outbox == []

    def test_an_expired_link_changes_nothing_and_leaves_the_pending_change(self) -> None:
        person, token = _request()
        PendingEmailChange.objects.update(expires_at=now())

        with pytest.raises(ConfirmLinkUnusable):
            confirm_email_change.execute(token)

        person.refresh_from_db()
        assert person.email == "ana@example.com"
        assert PendingEmailChange.objects.count() == 1

    def test_an_address_taken_in_the_meantime_is_the_same_refusal(self) -> None:
        person, token = _request()
        a_person(email=NEW)

        with pytest.raises(ConfirmLinkUnusable):
            confirm_email_change.execute(token)

        person.refresh_from_db()
        assert person.email == "ana@example.com"
        assert PendingEmailChange.objects.count() == 0
        assert mail.outbox == []

    def test_a_notice_that_fails_to_send_keeps_the_new_login_email(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _person, token = _request()

        def boom(email: object, *, idempotency_key: str) -> None:
            raise EmailNotSent()

        monkeypatch.setattr(email_gateway, "send", boom)

        assert confirm_email_change.execute(token) == NEW
        assert "notice was not sent" in caplog.text
        assert token not in caplog.text

    def test_no_notice_when_the_previous_address_is_blank(self) -> None:
        person = a_person(email="")
        person.email = ""
        person.save(update_fields=["email"])
        email_change_gateway.create_pending(person.pk, NEW, hash_token("raw-token"), now())

        assert confirm_email_change.execute("raw-token") == NEW
        assert mail.outbox == []

    def test_no_notice_when_the_address_did_not_actually_change(self) -> None:
        person = a_person()
        email_change_gateway.create_pending(
            person.pk, "ana@example.com", hash_token("raw-token"), now()
        )

        assert confirm_email_change.execute("raw-token") == "ana@example.com"
        assert mail.outbox == []

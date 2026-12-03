from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

import pytest
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.utils.http import urlsafe_base64_decode

from apps.accounts._resend_helpers import FakeResend, Reply
from apps.accounts._reset_helpers import a_request, a_user, sent_to
from apps.accounts.domain.emails import OutgoingEmail
from apps.accounts.domain.exceptions import (
    EmailNotConfigured,
    EmailNotSent,
    EmailRejected,
    PasswordResetEmailNotFound,
)
from apps.accounts.domain.reset import RESEND_WINDOW
from apps.accounts.models import PasswordResetEmail
from apps.accounts.usecases import send_password_reset_email


@pytest.fixture(autouse=True)
def public_base_url(settings: Any) -> None:
    settings.PUBLIC_BASE_URL = "https://symban.app"
    settings.DEFAULT_FROM_EMAIL = "Symban <no-reply@symban.app>"


def the_link(text: str) -> str:
    [line] = [line for line in text.splitlines() if line.startswith("https://")]
    return line


def state(row: PasswordResetEmail) -> tuple[int | None, bool]:
    row.refresh_from_db()
    return row.user_id, row.sent_at is not None


@pytest.mark.integration
@pytest.mark.django_db
class TestSendPasswordResetEmail:
    def test_sends_to_the_account_and_marks_the_row_sent_for_it(self) -> None:
        ana = a_user("Ana@Example.com")
        row = a_request("ana@example.com")

        assert send_password_reset_email.execute(row.pk) is True

        [sent] = mail.outbox
        assert (sent.to, sent.from_email, sent.subject) == (
            ["Ana@Example.com"],
            "Symban <no-reply@symban.app>",
            "Reset your Symban password",
        )
        assert state(row) == (ana.pk, True)

    def test_the_link_is_on_the_public_host_and_its_token_is_valid(self) -> None:
        ana = a_user()

        send_password_reset_email.execute(a_request().pk)

        link = urlsplit(the_link(str(mail.outbox[0].body)))
        assert (link.scheme, link.netloc) == ("https", "symban.app")
        prefix, uidb64, token, end = link.path.split("/")[1:]
        assert (prefix, end) == ("password-reset", "")
        assert urlsafe_base64_decode(uidb64).decode() == str(ana.pk)
        assert default_token_generator.check_token(ana, token) is True

    def test_the_html_part_carries_the_same_link_and_the_expiry(self) -> None:
        a_user()

        send_password_reset_email.execute(a_request().pk)

        [sent] = mail.outbox
        assert isinstance(sent, EmailMultiAlternatives)
        [(html, mimetype)] = sent.alternatives
        assert mimetype == "text/html"
        assert f'href="{the_link(str(sent.body))}"' in str(html)
        assert "expires in 1 hour" in str(html)
        assert "expires in 1 hour" in sent.body

    @pytest.mark.parametrize(
        "make_account",
        [
            pytest.param(lambda: None, id="no-account"),
            pytest.param(lambda: a_user(is_active=False), id="inactive"),
            pytest.param(lambda: a_user(usable_password=False), id="unusable-password"),
            pytest.param(lambda: (a_user(), a_user("ANA@example.com")), id="shared-email"),
        ],
    )
    def test_sends_nothing_when_no_account_may_reset(self, make_account: Any) -> None:
        make_account()
        row = a_request()

        assert send_password_reset_email.execute(row.pk) is False

        assert (mail.outbox, state(row)) == ([], (None, False))

    def test_sends_nothing_inside_five_minutes_of_the_last_email(self) -> None:
        ana = a_user()
        sent_to(ana, ago=RESEND_WINDOW - timedelta(seconds=5))
        row = a_request()

        assert send_password_reset_email.execute(row.pk) is False

        assert (mail.outbox, state(row)) == ([], (None, False))

    def test_sends_again_once_five_minutes_are_over(self) -> None:
        ana = a_user()
        sent_to(ana, ago=RESEND_WINDOW)

        assert send_password_reset_email.execute(a_request().pk) is True
        assert len(mail.outbox) == 1

    def test_two_requests_in_a_row_send_one_email(self) -> None:
        a_user()
        first, second = a_request(), a_request()

        results = [send_password_reset_email.execute(r.pk) for r in (first, second)]

        assert (results, len(mail.outbox)) == ([True, False], 1)

    def test_idempotent_a_second_run_sends_nothing(self) -> None:
        a_user()
        row = a_request()

        results = [send_password_reset_email.execute(row.pk) for _ in range(2)]

        assert (results, len(mail.outbox)) == ([True, False], 1)

    def test_idempotent_a_replay_after_the_window_sends_nothing(self) -> None:
        # Reprocessed from the admin long after it ran: the rate limit lets
        # it through, the claim on its own row does not.
        a_user()
        row = a_request()
        send_password_reset_email.execute(row.pk)
        PasswordResetEmail.objects.filter(pk=row.pk).update(sent_at=row.created_at - RESEND_WINDOW)

        assert send_password_reset_email.execute(row.pk) is False
        assert len(mail.outbox) == 1

    def test_a_relay_failure_undoes_the_claim_and_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        a_user()
        row = a_request()

        def refuse(email: OutgoingEmail, *, idempotency_key: str) -> None:
            raise EmailNotSent()

        monkeypatch.setattr("apps.accounts.gateways.email_gateway.send", refuse)

        with pytest.raises(EmailNotSent):
            send_password_reset_email.execute(row.pk)

        assert state(row)[1] is False

    def test_any_failure_after_the_claim_undoes_it(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # #203 review: not only the relay; a rendering error must not leave
        # the row claimed forever.
        a_user()
        row = a_request()

        def broken(to: str, link: str) -> OutgoingEmail:
            raise ValueError("template")

        monkeypatch.setattr("apps.accounts.gateways.email_gateway.password_reset_email", broken)

        with pytest.raises(ValueError, match="template"):
            send_password_reset_email.execute(row.pk)

        assert state(row)[1] is False

    def test_without_email_configured_raises_before_claiming_and_sends_once_configured(
        self, settings: Any
    ) -> None:
        a_user()
        row = a_request()
        settings.PUBLIC_BASE_URL = ""

        with pytest.raises(EmailNotConfigured):
            send_password_reset_email.execute(row.pk)
        assert state(row) == (None, False)

        settings.PUBLIC_BASE_URL = "https://symban.app"
        assert send_password_reset_email.execute(row.pk) is True
        assert len(mail.outbox) == 1

    def test_a_reprocessed_job_sends_after_a_relay_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        a_user()
        row = a_request()
        with monkeypatch.context() as patched:
            patched.setattr(
                "apps.accounts.gateways.email_gateway.send",
                lambda email, idempotency_key: (_ for _ in ()).throw(EmailNotSent()),
            )
            with pytest.raises(EmailNotSent):
                send_password_reset_email.execute(row.pk)

        assert send_password_reset_email.execute(row.pk) is True
        assert len(mail.outbox) == 1

    def test_the_email_carries_the_requests_idempotency_key(self) -> None:
        a_user()
        row = a_request()

        send_password_reset_email.execute(row.pk)

        [sent] = mail.outbox
        assert sent.extra_headers["Resend-Idempotency-Key"] == f"password-reset/{row.pk}"

    def test_a_provider_refusal_undoes_the_claim_and_raises(self, fake_resend: FakeResend) -> None:
        a_user()
        row = a_request()
        fake_resend.replies.append(Reply(422, {"name": "invalid_from_address"}))

        with pytest.raises(EmailRejected):
            send_password_reset_email.execute(row.pk)

        assert state(row)[1] is False

    def test_a_malformed_acceptance_does_not_mark_the_reset_sent(
        self, fake_resend: FakeResend
    ) -> None:
        a_user()
        row = a_request()
        fake_resend.replies.append(Reply(200, {"ok": True}))

        with pytest.raises(EmailNotSent):
            send_password_reset_email.execute(row.pk)

        assert state(row)[1] is False

    def test_replay_after_a_malformed_acceptance_sends_one_email(
        self, fake_resend: FakeResend
    ) -> None:
        ana = a_user()
        row = a_request()
        fake_resend.replies.append(Reply(200, "<html>error code: 1010</html>"))

        with pytest.raises(EmailNotSent):
            send_password_reset_email.execute(row.pk)
        assert send_password_reset_email.execute(row.pk) is True

        key = f"password-reset/{row.pk}"
        assert [r.headers["Idempotency-Key"] for r in fake_resend.requests] == [key, key]
        assert len(fake_resend.accepted) == 1
        assert state(row) == (ana.pk, True)

    def test_replay_after_lost_response_sends_one_email(self, fake_resend: FakeResend) -> None:
        # Resend accepted the first POST but its answer never came back (a
        # timeout): the job fails and gives its claim back. Reprocessing it
        # sends the same key with a new token; Resend answers 409
        # invalid_idempotent_request, which counts as sent.
        ana = a_user()
        row = a_request()
        fake_resend.replies.append(Reply(delay=1.0))

        with pytest.raises(EmailNotSent):
            send_password_reset_email.execute(row.pk)
        assert send_password_reset_email.execute(row.pk) is True

        key = f"password-reset/{row.pk}"
        assert [r.headers["Idempotency-Key"] for r in fake_resend.requests] == [key, key]
        assert len(fake_resend.accepted) == 1
        assert state(row) == (ana.pk, True)

    def test_a_missing_row_raises_not_found(self) -> None:
        with pytest.raises(PasswordResetEmailNotFound):
            send_password_reset_email.execute(999_999)

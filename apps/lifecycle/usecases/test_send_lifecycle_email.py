from datetime import timedelta
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.test import Client
from django.utils import timezone

from apps.accounts.domain.emails import OutgoingEmail
from apps.accounts.domain.exceptions import EmailNotConfigured, EmailNotSent, EmailRejected
from apps.accounts.gateways.resend_backend import IDEMPOTENCY_HEADER
from apps.lifecycle._owner_helpers import an_owner, connect_an_agent, workspace_of
from apps.lifecycle.domain.emails import DueEmail, EmailKind
from apps.lifecycle.domain.exceptions import LifecycleEmailNotFound, PlaceholderInEmail
from apps.lifecycle.domain.timing import MAX_ATTEMPTS, RETRY_AFTER
from apps.lifecycle.gateways import lifecycle_email_gateway
from apps.lifecycle.models import EmailOptOut, LifecycleEmail
from apps.lifecycle.usecases import send_lifecycle_email

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

SEND = "apps.accounts.gateways.email_gateway.send"


def a_due_email(person: User | None = None) -> LifecycleEmail:
    """The activation email of a new owner, written as the sweep writes it."""
    person = person or an_owner(email="ana@example.com", joined_ago=timedelta(days=2))
    lifecycle_email_gateway.record(
        [DueEmail(person.pk, workspace_of(person).pk, EmailKind.ACTIVATION)]
    )
    return LifecycleEmail.objects.get(person=person, kind=EmailKind.ACTIVATION)


def state(email: LifecycleEmail) -> tuple[str, int, str, bool]:
    email.refresh_from_db()
    return email.status, email.attempts, email.last_error, email.sent_at is not None


def refuse_with(error: Exception) -> Any:
    """A stand-in for email_gateway.send (Resend is external, CLAUDE.md
    "Mock policy"). Any: it replaces a function of another signature."""

    def send(
        email: OutgoingEmail, *, idempotency_key: str, headers: dict[str, str] | None = None
    ) -> None:
        raise error

    return send


def let_the_retry_wait_pass(email: LifecycleEmail) -> None:
    LifecycleEmail.objects.filter(pk=email.pk).update(
        claimed_at=timezone.now() - RETRY_AFTER - timedelta(minutes=1)
    )


@pytest.mark.usefixtures("emails_on")
class TestSend:
    def test_sends_the_email_once_and_marks_it_sent(self) -> None:
        email = a_due_email()

        assert send_lifecycle_email.execute(email.pk) is True

        [sent] = mail.outbox
        assert (sent.to, sent.from_email) == (
            ["ana@example.com"],
            "Symban <no-reply@symban.example>",
        )
        assert "https://symban.example/boards/welcome/" in sent.body
        assert sent.extra_headers[IDEMPOTENCY_HEADER] == f"lifecycle-activation-{email.person_id}"
        assert state(email) == ("sent", 1, "", True)

    def test_the_email_carries_its_one_click_unsubscribe(self, client: Client) -> None:
        email = a_due_email()
        send_lifecycle_email.execute(email.pk)

        [sent] = mail.outbox
        link = sent.extra_headers["List-Unsubscribe"].strip("<>")
        assert link.startswith("https://symban.example/email/unsubscribe/")
        assert sent.extra_headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
        assert link in sent.body

        # The mail client's button: a POST to the header's URL, no session.
        client.post(link.removeprefix("https://symban.example"))
        assert EmailOptOut.objects.filter(person_id=email.person_id).exists()

    def test_replay_job_after_success_sends_nothing(self) -> None:
        email = a_due_email()
        send_lifecycle_email.execute(email.pk)

        assert send_lifecycle_email.execute(email.pk) is False

        assert len(mail.outbox) == 1
        assert state(email) == ("sent", 1, "", True)

    def test_skips_an_email_no_longer_due(self) -> None:
        email = a_due_email()
        connect_an_agent(workspace_of(email.person))

        assert send_lifecycle_email.execute(email.pk) is False

        assert mail.outbox == []
        assert state(email) == ("skipped", 0, "", False)

    def test_skips_who_opted_out_since_the_sweep(self) -> None:
        email = a_due_email()
        EmailOptOut.objects.create(person=email.person)

        assert send_lifecycle_email.execute(email.pk) is False

        assert mail.outbox == []
        assert state(email)[0] == "skipped"

    def test_transient_failure_keeps_pending_and_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        email = a_due_email()
        monkeypatch.setattr(SEND, refuse_with(EmailNotSent()))

        with pytest.raises(EmailNotSent):
            send_lifecycle_email.execute(email.pk)

        assert state(email) == ("pending", 1, "EmailNotSent", False)

    def test_replay_after_a_transient_failure_waits_then_sends_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        email = a_due_email()
        with monkeypatch.context() as patched:
            patched.setattr(SEND, refuse_with(EmailNotSent()))
            with pytest.raises(EmailNotSent):
                send_lifecycle_email.execute(email.pk)

        assert send_lifecycle_email.execute(email.pk) is False
        let_the_retry_wait_pass(email)
        assert send_lifecycle_email.execute(email.pk) is True

        assert len(mail.outbox) == 1
        assert state(email) == ("sent", 2, "", True)

    def test_the_last_transient_failure_marks_it_failed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        email = a_due_email()
        LifecycleEmail.objects.filter(pk=email.pk).update(attempts=MAX_ATTEMPTS - 1)
        monkeypatch.setattr(SEND, refuse_with(EmailNotSent()))

        with pytest.raises(EmailNotSent):
            send_lifecycle_email.execute(email.pk)

        assert state(email) == ("failed", MAX_ATTEMPTS, "EmailNotSent", False)

    def test_a_refusal_marks_it_failed_and_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        email = a_due_email()
        monkeypatch.setattr(SEND, refuse_with(EmailRejected()))

        with pytest.raises(EmailRejected):
            send_lifecycle_email.execute(email.pk)

        assert state(email) == ("failed", 1, "EmailRejected", False)
        assert send_lifecycle_email.execute(email.pk) is False

    def test_without_email_configured_raises_before_claiming(self, settings: Any) -> None:
        email = a_due_email()
        settings.PUBLIC_BASE_URL = ""

        with pytest.raises(EmailNotConfigured):
            send_lifecycle_email.execute(email.pk)

        assert state(email) == ("pending", 0, "", False)

    def test_sends_nothing_while_the_emails_are_off(self, settings: Any) -> None:
        email = a_due_email()
        settings.LIFECYCLE_EMAILS_ENABLED = False

        assert send_lifecycle_email.execute(email.pk) is False

        assert mail.outbox == []
        assert state(email) == ("pending", 0, "", False)

    def test_a_missing_row_raises_not_found(self) -> None:
        with pytest.raises(LifecycleEmailNotFound):
            send_lifecycle_email.execute(0)


@pytest.mark.usefixtures("emails_on", "unapproved_text")
def test_refuses_to_send_growths_placeholders() -> None:
    # A text not yet approved: the flag on must not mail it.
    email = a_due_email()

    with pytest.raises(PlaceholderInEmail):
        send_lifecycle_email.execute(email.pk)

    assert mail.outbox == []
    assert state(email) == ("pending", 0, "", False)

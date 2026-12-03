from typing import Any

import pytest
from django.core import mail
from django.utils.timezone import now

from apps.accounts._resend_helpers import FakeResend, Reply
from apps.accounts.domain.exceptions import EmailNotConfigured, EmailNotSent
from apps.accounts.gateways import email_gateway
from apps.workspaces._accept_helpers import a_user
from apps.workspaces._signup_helpers import (
    EMAIL,
    a_pending_signup,
    expire,
    open_signup_settings,
    reload,
    set_fields,
)
from apps.workspaces.domain.exceptions import PendingSignupNotFound
from apps.workspaces.domain.invitations import hash_token
from apps.workspaces.gateways import signup_gateway
from apps.workspaces.usecases import send_signup_email

LINK = "https://symban.example/signup/"


@pytest.fixture(autouse=True)
def _signup_on(db: None, settings: Any) -> None:
    open_signup_settings(settings)


def _token_in(body: object) -> str:
    text = str(body)
    start = text.index(LINK) + len(LINK)
    return text[start : text.index("/", start)]


@pytest.mark.integration
class TestSendSignupEmail:
    def test_sends_the_link_that_opens_this_signup(self) -> None:
        pending = a_pending_signup(sent=False)

        assert send_signup_email.execute(pending.pk) is True

        [message] = mail.outbox
        assert (message.to, message.subject) == ([EMAIL], "Create your Symban account")
        assert hash_token(_token_in(message.body)) == pending.token_hash
        html = message.alternatives[0][0]  # type: ignore[union-attr]  # EmailMultiAlternatives
        assert _token_in(str(html)) == _token_in(message.body)
        assert "expires in 1 day" in message.body
        assert message.extra_headers["Resend-Idempotency-Key"] == f"signup/{pending.pk}"
        assert reload(pending).sent_at is not None

    def test_an_address_with_an_account_gets_no_link(self) -> None:
        a_user(email="Ana@Example.com")
        pending = a_pending_signup(sent=False)

        assert send_signup_email.execute(pending.pk) is True

        [message] = mail.outbox
        assert (message.to, message.subject) == ([EMAIL], "You already have a Symban account")
        assert "/signup/" not in message.body
        assert "https://symban.example/login/" in message.body.splitlines()
        assert message.extra_headers["Resend-Idempotency-Key"] == f"signup/{pending.pk}"

    def test_replay_sends_once(self) -> None:
        pending = a_pending_signup(sent=False)

        assert send_signup_email.execute(pending.pk) is True
        assert send_signup_email.execute(pending.pk) is False

        assert len(mail.outbox) == 1

    def test_a_run_that_read_before_another_claimed_sends_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pending = a_pending_signup(sent=False)
        stale = signup_gateway.get(pending.pk)
        assert send_signup_email.execute(pending.pk) is True
        monkeypatch.setattr(signup_gateway, "get", lambda pending_id: stale)

        assert send_signup_email.execute(pending.pk) is False
        assert len(mail.outbox) == 1

    @pytest.mark.parametrize("state", ["expired", "used"])
    def test_sends_nothing_for_a_link_that_can_no_longer_be_used(self, state: str) -> None:
        pending = a_pending_signup(sent=False)
        if state == "expired":
            expire(pending)
        else:
            set_fields(pending, used_at=now())

        assert send_signup_email.execute(pending.pk) is False
        assert mail.outbox == []
        assert reload(pending).sent_at is None

    def test_a_missing_row_is_not_found(self) -> None:
        with pytest.raises(PendingSignupNotFound):
            send_signup_email.execute(424242)

    def test_without_email_it_claims_nothing(self, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = ""
        pending = a_pending_signup(sent=False)

        with pytest.raises(EmailNotConfigured):
            send_signup_email.execute(pending.pk)

        assert reload(pending).sent_at is None

    def test_a_lost_answer_is_retried_with_the_same_key_and_link(
        self, fake_resend: FakeResend
    ) -> None:
        # Resend took the first POST but its answer never came back. The
        # reprocessed job sends the same key and the same link, which Resend
        # dedupes, and the link in the inbox opens the row.
        pending = a_pending_signup(sent=False)
        fake_resend.replies.append(Reply(delay=1.0))

        with pytest.raises(EmailNotSent):
            send_signup_email.execute(pending.pk)
        assert reload(pending).sent_at is None
        assert send_signup_email.execute(pending.pk) is True

        first, second = fake_resend.requests
        key = f"signup/{pending.pk}"
        assert [r.headers["Idempotency-Key"] for r in (first, second)] == [key, key]
        assert first.body == second.body
        assert len(fake_resend.accepted) == 1
        assert hash_token(_token_in(first.body["text"])) == pending.token_hash

    def test_a_template_error_after_the_claim_is_undone(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pending = a_pending_signup(sent=False)

        def broken(*args: object) -> None:
            raise RuntimeError("template")

        monkeypatch.setattr(email_gateway, "signup_email", broken)

        with pytest.raises(RuntimeError):
            send_signup_email.execute(pending.pk)
        assert reload(pending).sent_at is None

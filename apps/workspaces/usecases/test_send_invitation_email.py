from typing import TYPE_CHECKING, Any

import pytest
from django.core import mail
from django.utils import timezone
from django.utils.timezone import now

from apps.accounts._resend_helpers import FakeResend, Reply
from apps.accounts.domain.exceptions import EmailNotConfigured, EmailNotSent
from apps.accounts.gateways import email_gateway
from apps.workspaces._invitations_helpers import an_invitation, expire, reload, set_fields
from apps.workspaces.domain.exceptions import InvitationNotFound
from apps.workspaces.domain.invitations import hash_token
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory
from apps.workspaces.gateways import invitation_gateway
from apps.workspaces.usecases import send_invitation_email

if TYPE_CHECKING:
    from apps.workspaces.models import Invitation

LINK = "https://symban.example/invite/"


@pytest.fixture
def invitation(db: None, settings: Any) -> "Invitation":
    settings.PUBLIC_BASE_URL = "https://symban.example"
    olga = UserFactory.create(first_name="Olga", last_name="Owner")
    membership = MembershipFactory.create(
        user=olga, workspace=WorkspaceFactory.create(name="Acme"), role="owner"
    )
    return an_invitation(membership.workspace_id, olga.pk)


def _token_in(body: object) -> str:
    """The token of the accept link in an email body (Django types the
    body as str or a lazy string)."""
    text = str(body)
    start = text.index(LINK) + len(LINK)
    return text[start : text.index("/", start)]


@pytest.mark.integration
class TestSendInvitationEmail:
    def test_sends_the_link_that_opens_this_invitation(self, invitation: "Invitation") -> None:
        assert send_invitation_email.execute(invitation.pk) is True

        [message] = mail.outbox
        assert message.to == ["ana@example.com"]
        assert message.subject == "Olga Owner invited you to Acme on Symban"
        assert hash_token(_token_in(message.body)) == invitation.token_hash
        html = message.alternatives[0][0]  # type: ignore[attr-defined]  # EmailMultiAlternatives
        assert _token_in(str(html)) == _token_in(message.body)
        expires = timezone.localtime(invitation.expires_at).strftime("%b %-d, %Y")
        assert f"The link works once and expires on {expires}." in message.body
        assert message.extra_headers["Resend-Idempotency-Key"] == f"invitation/{invitation.pk}/1"
        assert reload(invitation).sent_version == 1

    def test_replay_sends_once(self, invitation: "Invitation") -> None:
        assert send_invitation_email.execute(invitation.pk) is True
        assert send_invitation_email.execute(invitation.pk) is False

        assert len(mail.outbox) == 1

    def test_a_run_that_read_before_another_claimed_sends_nothing(
        self, invitation: "Invitation", monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Two runs read the invitation unsent at the same time; the first
        # claims and sends. The second, still holding its stale read, loses
        # the compare-and-set on sent_version.
        stale = invitation_gateway.get(invitation.pk)
        assert send_invitation_email.execute(invitation.pk) is True
        monkeypatch.setattr(invitation_gateway, "get", lambda invitation_id: stale)

        assert send_invitation_email.execute(invitation.pk) is False
        assert len(mail.outbox) == 1

    def test_two_jobs_after_a_quick_resend_send_the_newest_link_once(
        self, invitation: "Invitation"
    ) -> None:
        # The invite's job had not run yet when the owner clicked Resend.
        invitation_gateway.rotate(invitation.pk, now())

        results = [send_invitation_email.execute(invitation.pk) for _ in range(2)]

        assert results == [True, False]
        [message] = mail.outbox
        assert hash_token(_token_in(message.body)) == reload(invitation).token_hash
        assert message.extra_headers["Resend-Idempotency-Key"] == f"invitation/{invitation.pk}/2"

    def test_a_resend_after_the_first_email_sends_another(self, invitation: "Invitation") -> None:
        send_invitation_email.execute(invitation.pk)
        invitation_gateway.rotate(invitation.pk, now())

        assert send_invitation_email.execute(invitation.pk) is True

        first, second = (_token_in(m.body) for m in mail.outbox)
        assert first != second
        assert hash_token(second) == reload(invitation).token_hash

    @pytest.mark.parametrize("end", ["revoked", "accepted", "expired"])
    def test_sends_nothing_for_an_invitation_that_ended(
        self, invitation: "Invitation", end: str
    ) -> None:
        if end == "expired":
            expire(invitation)
        else:
            set_fields(invitation, status=end)

        assert send_invitation_email.execute(invitation.pk) is False
        assert (mail.outbox, reload(invitation).sent_version) == ([], 0)

    def test_names_someone_when_the_inviter_is_gone(self, invitation: "Invitation") -> None:
        set_fields(invitation, invited_by=None)

        send_invitation_email.execute(invitation.pk)

        assert mail.outbox[0].subject == "Someone invited you to Acme on Symban"

    def test_refuses_without_email_and_claims_nothing(
        self, invitation: "Invitation", settings: Any
    ) -> None:
        settings.PUBLIC_BASE_URL = ""

        with pytest.raises(EmailNotConfigured):
            send_invitation_email.execute(invitation.pk)

        assert reload(invitation).sent_version == 0

    def test_a_failed_send_gives_the_claim_back(
        self, invitation: "Invitation", monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def down(*args: object, **kwargs: object) -> None:
            raise EmailNotSent()

        monkeypatch.setattr(email_gateway, "send", down)
        with pytest.raises(EmailNotSent):
            send_invitation_email.execute(invitation.pk)
        assert reload(invitation).sent_version == 0

        monkeypatch.undo()
        assert send_invitation_email.execute(invitation.pk) is True
        assert len(mail.outbox) == 1

    def test_replay_after_lost_response_sends_one_email(
        self, invitation: "Invitation", fake_resend: FakeResend
    ) -> None:
        # Resend accepted the first POST but its answer never came back (a
        # timeout). The reprocessed job sends the same key with the same
        # link, which is what Resend dedupes, and the link in the inbox is
        # the one stored.
        fake_resend.replies.append(Reply(delay=1.0))

        with pytest.raises(EmailNotSent):
            send_invitation_email.execute(invitation.pk)
        assert send_invitation_email.execute(invitation.pk) is True

        first, second = fake_resend.requests
        key = f"invitation/{invitation.pk}/1"
        assert [r.headers["Idempotency-Key"] for r in (first, second)] == [key, key]
        assert first.body == second.body
        assert len(fake_resend.accepted) == 1
        assert hash_token(_token_in(first.body["text"])) == invitation.token_hash

    def test_a_missing_invitation_raises_not_found(self, db: None) -> None:
        with pytest.raises(InvitationNotFound):
            send_invitation_email.execute(999_999)

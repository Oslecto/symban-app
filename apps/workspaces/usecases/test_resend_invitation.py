from datetime import timedelta
from typing import Any

import pytest
from django.core import mail
from django.utils.timezone import now
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.agents.domain.actors import Actor
from apps.dispatches.domain.events import DispatchEvent, SubjectKind, change_event_id
from apps.workspaces._invitations_helpers import an_invitation, expire, jobs, reload, token_of
from apps.workspaces._members_helpers import People
from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import InvitationNotFound, NotAnOwner, TooManyInvitations
from apps.workspaces.domain.invitations import INVITATION_LIFETIME, hash_token
from apps.workspaces.factories import MembershipFactory
from apps.workspaces.gateways import invitation_gateway
from apps.workspaces.usecases import resend_invitation


@pytest.fixture
def ws(db: None) -> People:
    return People()


@pytest.mark.integration
class TestResendInvitation:
    def test_makes_a_new_link_and_queues_its_email(
        self, ws: People, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        row = an_invitation(ws.id, ws.owner.id, role=Role.OWNER)
        old_token = token_of(row)

        with django_capture_on_commit_callbacks() as callbacks:
            email = resend_invitation.execute(ws.id, row.pk, actor=ws.owner)

        resent = reload(row)
        assert email == "ana@example.com"
        assert (resent.version, resent.role, resent.status) == (2, "owner", "pending")
        # The emailed link stops working: its hash is no longer stored.
        assert resent.token_hash != hash_token(old_token)
        assert resent.token_hash == hash_token(token_of(resent))
        assert jobs(callbacks) == 1

    def test_gives_an_expired_invitation_seven_more_days(self, ws: People) -> None:
        row = an_invitation(ws.id, ws.owner.id)
        expire(row)
        before = now()

        resend_invitation.execute(ws.id, row.pk, actor=ws.owner)

        assert reload(row).expires_at >= before + INVITATION_LIFETIME - timedelta(seconds=1)

    def test_publishes_each_resend_with_its_version(self, ws: People) -> None:
        row = an_invitation(ws.id, ws.owner.id)

        resend_invitation.execute(ws.id, row.pk, actor=ws.owner)
        resend_invitation.execute(ws.id, row.pk, actor=ws.owner)

        assert [(d.event, d.payload["change"]["revision"]) for d in ws.rows()] == [
            ("invitation.resent", 2),
            ("invitation.resent", 3),
        ]
        assert ws.rows()[0].event_id == change_event_id(
            DispatchEvent.INVITATION_RESENT, SubjectKind.INVITATION, row.pk, 2
        )

    def test_another_workspace_invitation_is_not_found(self, ws: People) -> None:
        elsewhere = MembershipFactory.create(role="owner")
        theirs = an_invitation(elsewhere.workspace_id, elsewhere.user_id)

        with pytest.raises(InvitationNotFound):
            resend_invitation.execute(ws.id, theirs.pk, actor=ws.owner)

        assert reload(theirs).version == 1

    def test_a_revoked_invitation_is_not_found(self, ws: People) -> None:
        row = an_invitation(ws.id, ws.owner.id)
        invitation_gateway.revoke(row.pk)

        with pytest.raises(InvitationNotFound):
            resend_invitation.execute(ws.id, row.pk, actor=ws.owner)

        assert reload(row).version == 1

    @pytest.mark.parametrize("who", ["member", "agent"])
    def test_only_an_owner_resends(self, ws: People, who: str) -> None:
        row = an_invitation(ws.id, ws.owner.id)
        actor = ws.member if who == "member" else Actor.agent(ws.owner.id)

        with pytest.raises(NotAnOwner):
            resend_invitation.execute(ws.id, row.pk, actor=actor)

        assert (reload(row).version, ws.rows()) == (1, [])

    def test_refuses_past_the_same_quota_and_keeps_the_link(
        self,
        ws: People,
        settings: Any,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        settings.INVITATIONS_ENABLED = True
        settings.INVITATION_OWNER_MAX_PER_HOUR = 1
        settings.INVITATION_OWNER_MAX_PER_DAY = 100
        settings.INVITATION_WORKSPACE_MAX_PER_HOUR = 100
        settings.INVITATION_WORKSPACE_MAX_PER_DAY = 100
        invite = an_invitation(ws.id, ws.owner.id)
        resend_invitation.execute(ws.id, invite.pk, actor=ws.owner)
        token = token_of(invite)
        sent = len(mail.outbox)

        with django_capture_on_commit_callbacks(execute=True), pytest.raises(TooManyInvitations):
            resend_invitation.execute(ws.id, invite.pk, actor=ws.owner)

        row = reload(invite)
        assert row.version == 2
        assert token_of(row) == token
        assert len(mail.outbox) == sent

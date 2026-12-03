import pytest

from apps.agents.domain.actors import Actor
from apps.dispatches.domain.events import DispatchEvent, SubjectKind, change_event_id
from apps.workspaces._invitations_helpers import an_invitation, reload, set_fields
from apps.workspaces._members_helpers import People
from apps.workspaces.domain.exceptions import InvitationNotFound, NotAnOwner
from apps.workspaces.factories import MembershipFactory
from apps.workspaces.usecases import revoke_invitation


@pytest.fixture
def ws(db: None) -> People:
    return People()


@pytest.mark.integration
class TestRevokeInvitation:
    def test_revokes_and_publishes_it(self, ws: People) -> None:
        row = an_invitation(ws.id, ws.owner.id)

        email = revoke_invitation.execute(ws.id, row.pk, actor=ws.owner)

        assert (email, reload(row).status) == ("ana@example.com", "revoked")
        [delivery] = ws.rows()
        change = delivery.payload["change"]
        assert (delivery.event, change["subject"], change["revision"], change["details"]) == (
            "invitation.revoked",
            {"kind": "invitation", "id": row.pk, "name": "Member invitation"},
            1,
            {"role": "member"},
        )
        assert delivery.event_id == change_event_id(
            DispatchEvent.INVITATION_REVOKED, SubjectKind.INVITATION, row.pk, 1
        )

    def test_replay_revokes_and_publishes_once(self, ws: People) -> None:
        row = an_invitation(ws.id, ws.owner.id)

        revoke_invitation.execute(ws.id, row.pk, actor=ws.owner)
        email = revoke_invitation.execute(ws.id, row.pk, actor=ws.owner)

        assert (email, reload(row).status) == ("ana@example.com", "revoked")
        assert [d.event for d in ws.rows()] == ["invitation.revoked"]

    def test_an_accepted_invitation_is_not_found(self, ws: People) -> None:
        row = an_invitation(ws.id, ws.owner.id)
        set_fields(row, status="accepted")

        with pytest.raises(InvitationNotFound):
            revoke_invitation.execute(ws.id, row.pk, actor=ws.owner)

        assert (reload(row).status, ws.rows()) == ("accepted", [])

    def test_another_workspace_invitation_is_not_found(self, ws: People) -> None:
        elsewhere = MembershipFactory.create(role="owner")
        theirs = an_invitation(elsewhere.workspace_id, elsewhere.user_id)

        with pytest.raises(InvitationNotFound):
            revoke_invitation.execute(ws.id, theirs.pk, actor=ws.owner)

        assert reload(theirs).status == "pending"

    @pytest.mark.parametrize("who", ["member", "agent"])
    def test_only_an_owner_revokes(self, ws: People, who: str) -> None:
        row = an_invitation(ws.id, ws.owner.id)
        actor = ws.member if who == "member" else Actor.agent(ws.owner.id)

        with pytest.raises(NotAnOwner):
            revoke_invitation.execute(ws.id, row.pk, actor=actor)

        assert (reload(row).status, ws.rows()) == ("pending", [])

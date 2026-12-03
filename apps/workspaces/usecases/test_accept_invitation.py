import pytest

from apps.agents.domain.actors import Actor
from apps.dispatches.domain.events import DispatchEvent, SubjectKind, change_event_id
from apps.workspaces._accept_helpers import (
    Invited,
    a_user,
    membership_of,
    own_workspace,
    person_of,
    status_of,
    workspace_exists,
)
from apps.workspaces._invitations_helpers import expire
from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import (
    AlreadyMember,
    InvitationUnusable,
    WorkspaceNotEmpty,
    WrongAccount,
)
from apps.workspaces.usecases import accept_invitation, remove_member


@pytest.fixture
def ws(db: None) -> Invited:
    return Invited()


@pytest.mark.integration
class TestAccept:
    def test_joins_with_the_invitation_role_and_publishes_it(self, ws: Invited) -> None:
        ana = a_user()

        name = accept_invitation.execute(ws.token, person_of(ana))

        assert name == ws.task.column.board.workspace.name
        assert membership_of(ana) == (ws.id, "member")
        assert status_of(ws.invitation) == "accepted"
        [delivery] = [d for d in ws.rows() if d.event == "invitation.accepted"]
        change = delivery.payload["change"]
        assert (change["subject"], change["revision"], change["details"]) == (
            {"kind": "invitation", "id": ws.invitation.pk, "name": "Member invitation"},
            1,
            {"role": "member"},
        )
        assert (delivery.payload["actor"], delivery.payload["mcp"]) == (
            {"kind": "person", "id": ana.pk, "name": "Ana"},
            {"tool": "list_people", "arguments": {}},
        )
        assert delivery.event_id == change_event_id(
            DispatchEvent.INVITATION_ACCEPTED, SubjectKind.INVITATION, ws.invitation.pk, 1
        )
        assert "ana@example.com" not in str(delivery.payload)

    def test_an_owner_invitation_makes_an_owner(self, db: None) -> None:
        ws = Invited(role=Role.OWNER)
        ana = a_user()

        accept_invitation.execute(ws.token, person_of(ana))

        assert membership_of(ana) == (ws.id, "owner")

    def test_leaves_an_empty_workspace_of_their_own_behind(self, ws: Invited) -> None:
        ana = a_user()
        empty = own_workspace(ana)

        accept_invitation.execute(ws.token, person_of(ana))

        assert membership_of(ana) == (ws.id, "member")
        assert workspace_exists(empty.pk) is False

    def test_a_person_removed_from_a_workspace_joins(self, ws: Invited) -> None:
        ana = a_user()
        old = own_workspace(ana, others=1)
        [other] = [m.user for m in old.memberships.exclude(user=ana)]
        old.memberships.filter(user=other).update(role="owner")
        remove_member.execute(old.pk, ana.pk, actor=Actor.person(other.pk))

        accept_invitation.execute(ws.token, person_of(ana))

        assert membership_of(ana) == (ws.id, "member")
        assert workspace_exists(old.pk) is True


@pytest.mark.integration
class TestRefused:
    """A refusal changes nothing: the invitation stays pending, so the
    person can come back once the reason is gone."""

    @pytest.mark.parametrize(("boards", "others"), [(1, 0), (0, 1)])
    def test_a_workspace_with_boards_or_people(self, ws: Invited, boards: int, others: int) -> None:
        ana = a_user()
        mine = own_workspace(ana, boards=boards, others=others)

        with pytest.raises(WorkspaceNotEmpty):
            accept_invitation.execute(ws.token, person_of(ana))

        assert membership_of(ana) == (mine.pk, "owner")
        assert (status_of(ws.invitation), ws.accepted()) == ("pending", [])

    def test_another_account(self, ws: Invited) -> None:
        bia = a_user(email="bia@example.com", first_name="Bia")

        with pytest.raises(WrongAccount):
            accept_invitation.execute(ws.token, person_of(bia))

        assert (membership_of(bia), status_of(ws.invitation)) == (None, "pending")

    def test_a_member_already(self, ws: Invited) -> None:
        ana = a_user()
        ws.member_membership.user = ana
        ws.member_membership.save()

        with pytest.raises(AlreadyMember):
            accept_invitation.execute(ws.token, person_of(ana))

        assert status_of(ws.invitation) == "pending"

    def test_an_expired_invitation(self, ws: Invited) -> None:
        ana = a_user()
        expire(ws.invitation)

        with pytest.raises(InvitationUnusable):
            accept_invitation.execute(ws.token, person_of(ana))

        assert membership_of(ana) is None


@pytest.mark.integration
class TestReplay:
    def test_replay_accepts_once(self, ws: Invited) -> None:
        """Two clicks, two tabs: the second finds the invitation used."""
        ana = a_user()
        accept_invitation.execute(ws.token, person_of(ana))

        with pytest.raises(InvitationUnusable):
            accept_invitation.execute(ws.token, person_of(ana))

        assert membership_of(ana) == (ws.id, "member")
        assert len(ws.accepted()) == 1

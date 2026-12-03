import pytest

from apps.agents.domain.actors import Actor
from apps.dispatches.domain.events import DispatchEvent, SubjectKind, change_event_id
from apps.workspaces._members_helpers import People
from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import LastOwner, MemberNotFound, NotAnOwner
from apps.workspaces.factories import MembershipFactory
from apps.workspaces.gateways import membership_gateway
from apps.workspaces.usecases import change_member_role


def _roles(ws: People) -> dict[int, tuple[str, int]]:
    return {m.user_id: (m.role, m.revision) for m in membership_gateway.list_members(ws.id)}


@pytest.fixture
def ws(db: None) -> People:
    return People()


@pytest.mark.integration
class TestChangeMemberRole:
    def test_an_owner_makes_a_member_an_owner(self, ws: People) -> None:
        member = change_member_role.execute(ws.id, ws.member.id, Role.OWNER, actor=ws.owner)

        assert (member.person.id, member.person.display_name, member.role) == (
            ws.member.id,
            "Mia",
            Role.OWNER,
        )
        assert _roles(ws)[ws.member.id] == ("owner", 1)

    def test_publishes_the_change_to_the_workspace_webhook(self, ws: People) -> None:
        change_member_role.execute(ws.id, ws.member.id, Role.OWNER, actor=ws.owner)

        [row] = ws.rows()
        change = row.payload["change"]
        assert (row.event, change["subject"], change["revision"], change["details"]) == (
            "member.role_changed",
            {"kind": "member", "id": ws.member_membership.pk, "name": "Mia"},
            1,
            {"person_id": ws.member.id, "from": "member", "to": "owner"},
        )
        assert (row.payload["actor"]["kind"], row.payload["actor"]["id"]) == (
            "person",
            ws.owner.id,
        )
        assert row.payload["mcp"] == {"tool": "list_people", "arguments": {}}
        assert row.event_id == change_event_id(
            DispatchEvent.MEMBER_ROLE_CHANGED, SubjectKind.MEMBER, ws.member_membership.pk, 1
        )

    def test_an_owner_steps_down_while_another_owner_stays(self, ws: People) -> None:
        change_member_role.execute(ws.id, ws.member.id, Role.OWNER, actor=ws.owner)

        change_member_role.execute(ws.id, ws.owner.id, Role.MEMBER, actor=ws.owner)

        roles = _roles(ws)
        assert (roles[ws.owner.id], roles[ws.member.id]) == (("member", 1), ("owner", 1))

    def test_an_owner_demotes_another_owner(self, ws: People) -> None:
        change_member_role.execute(ws.id, ws.member.id, Role.OWNER, actor=ws.owner)

        change_member_role.execute(ws.id, ws.member.id, Role.MEMBER, actor=ws.owner)

        assert _roles(ws)[ws.member.id] == ("member", 2)
        assert [r.payload["change"]["revision"] for r in ws.rows()] == [1, 2]

    def test_the_last_owner_cannot_step_down(self, ws: People) -> None:
        with pytest.raises(LastOwner):
            change_member_role.execute(ws.id, ws.owner.id, Role.MEMBER, actor=ws.owner)

        assert _roles(ws)[ws.owner.id] == ("owner", 0)
        assert ws.rows() == []

    def test_a_member_cannot_change_roles(self, ws: People) -> None:
        with pytest.raises(NotAnOwner):
            change_member_role.execute(ws.id, ws.member.id, Role.OWNER, actor=ws.member)

        assert _roles(ws)[ws.member.id] == ("member", 0)
        assert ws.rows() == []

    def test_an_agent_cannot_change_roles(self, ws: People) -> None:
        with pytest.raises(NotAnOwner):
            change_member_role.execute(ws.id, ws.member.id, Role.OWNER, actor=Actor.agent(1))

        assert _roles(ws)[ws.member.id] == ("member", 0)

    def test_an_owner_of_another_workspace_cannot_change_roles(self, ws: People) -> None:
        stranger = Actor.person(MembershipFactory.create(role="owner").user_id)

        with pytest.raises(NotAnOwner):
            change_member_role.execute(ws.id, ws.member.id, Role.OWNER, actor=stranger)

        assert _roles(ws)[ws.member.id] == ("member", 0)

    def test_a_person_of_another_workspace_is_not_found(self, ws: People) -> None:
        other = MembershipFactory.create()

        with pytest.raises(MemberNotFound):
            change_member_role.execute(ws.id, other.user_id, Role.OWNER, actor=ws.owner)

        other.refresh_from_db()
        assert (other.role, other.revision) == ("member", 0)

    def test_replay_of_the_same_role_changes_and_publishes_nothing(self, ws: People) -> None:
        change_member_role.execute(ws.id, ws.member.id, Role.OWNER, actor=ws.owner)

        member = change_member_role.execute(ws.id, ws.member.id, Role.OWNER, actor=ws.owner)

        assert member.role is Role.OWNER
        assert _roles(ws)[ws.member.id] == ("owner", 1)
        assert len(ws.rows()) == 1

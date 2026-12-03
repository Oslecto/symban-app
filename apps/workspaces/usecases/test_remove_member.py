import pytest
from django.contrib.auth import get_user_model

from apps.agents.domain.actors import Actor
from apps.agents.gateways import workspace_token_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind, change_event_id
from apps.oauth.factories import oauth_connection
from apps.tasks.usecases import assign_task
from apps.workspaces._members_helpers import People
from apps.workspaces._teams_helpers import crew
from apps.workspaces.domain.entities import Person, Role
from apps.workspaces.domain.exceptions import CannotRemoveYourself, MemberNotFound, NotAnOwner
from apps.workspaces.domain.people import build_person
from apps.workspaces.factories import MembershipFactory, TeamMemberFactory
from apps.workspaces.gateways import membership_gateway
from apps.workspaces.usecases import change_member_role, get_current_workspace, remove_member


def _member_ids(ws: People) -> set[int]:
    return {m.user_id for m in membership_gateway.list_members(ws.id)}


@pytest.fixture
def ws(db: None) -> People:
    return People()


@pytest.mark.integration
class TestRemoveMember:
    def test_an_owner_removes_a_member(self, ws: People) -> None:
        person = remove_member.execute(ws.id, ws.member.id, actor=ws.owner)

        assert person == build_person(ws.member.id, "Mia", "", person.display_name)
        assert ws.member.id not in _member_ids(ws)
        assert get_user_model().objects.filter(pk=ws.member.id).exists()

    def test_publishes_the_removal_to_the_workspace_webhook(self, ws: People) -> None:
        remove_member.execute(ws.id, ws.member.id, actor=ws.owner)

        [row] = ws.rows()
        change = row.payload["change"]
        assert (row.event, change["subject"], change["revision"], change["details"]) == (
            "member.removed",
            {"kind": "member", "id": ws.member_membership.pk, "name": "Mia"},
            0,
            {"person_id": ws.member.id, "role": "member", "revoked_connections": 0},
        )
        assert row.event_id == change_event_id(
            DispatchEvent.MEMBER_REMOVED, SubjectKind.MEMBER, ws.member_membership.pk, 0
        )

    def test_an_owner_removes_another_owner(self, ws: People) -> None:
        change_member_role.execute(ws.id, ws.member.id, Role.OWNER, actor=ws.owner)

        remove_member.execute(ws.id, ws.member.id, actor=ws.owner)

        assert ws.member.id not in _member_ids(ws)
        assert ws.rows()[-1].payload["change"]["details"]["role"] == "owner"

    def test_keeps_the_tasks_assigned_to_the_person(self, ws: People) -> None:
        assign_task.execute(ws.id, ws.task.id, ws.member, actor=ws.owner)

        remove_member.execute(ws.id, ws.member.id, actor=ws.owner)

        assert list(ws.task.assignees.values_list("person_id", flat=True)) == [ws.member.id]

    def test_revokes_the_oauth_connections_the_person_approved_here(self, ws: People) -> None:
        theirs = oauth_connection(ws.id, ws.member.id)
        owners = oauth_connection(ws.id, ws.owner.id)

        remove_member.execute(ws.id, ws.member.id, actor=ws.owner)

        live = workspace_token_gateway.list_active_connections(ws.id)
        assert [c.pk for c in live] == [owners.pk]
        revoked = [r for r in ws.rows() if r.event == "workspace_token.revoked"]
        assert [r.payload["change"]["subject"]["id"] for r in revoked] == [theirs.pk]
        assert ws.rows()[-1].payload["change"]["details"]["revoked_connections"] == 1

    def test_the_person_gets_an_empty_workspace_of_their_own_next_time(self, ws: People) -> None:
        remove_member.execute(ws.id, ws.member.id, actor=ws.owner)

        workspace = get_current_workspace.execute(Person(ws.member.id, "Mia", "M", "#000"))

        assert workspace.pk != ws.id
        assert [(m.user_id, m.role) for m in membership_gateway.list_members(workspace.pk)] == [
            (ws.member.id, "owner")
        ]

    def test_a_member_cannot_remove_anyone(self, ws: People) -> None:
        with pytest.raises(NotAnOwner):
            remove_member.execute(ws.id, ws.owner.id, actor=ws.member)

        assert {ws.owner.id, ws.member.id} <= _member_ids(ws)
        assert ws.rows() == []

    def test_an_agent_cannot_remove_anyone(self, ws: People) -> None:
        with pytest.raises(NotAnOwner):
            remove_member.execute(ws.id, ws.member.id, actor=Actor.agent(ws.manager.id))

        assert ws.member.id in _member_ids(ws)

    def test_an_owner_cannot_remove_themselves(self, ws: People) -> None:
        change_member_role.execute(ws.id, ws.member.id, Role.OWNER, actor=ws.owner)

        with pytest.raises(CannotRemoveYourself):
            remove_member.execute(ws.id, ws.owner.id, actor=ws.owner)

        assert ws.owner.id in _member_ids(ws)

    def test_a_person_of_another_workspace_is_not_found(self, ws: People) -> None:
        other = MembershipFactory.create()

        with pytest.raises(MemberNotFound):
            remove_member.execute(ws.id, other.user_id, actor=ws.owner)

        other.refresh_from_db()
        assert other.workspace_id != ws.id

    def test_replay_after_the_removal_changes_nothing(self, ws: People) -> None:
        remove_member.execute(ws.id, ws.member.id, actor=ws.owner)

        with pytest.raises(MemberNotFound):
            remove_member.execute(ws.id, ws.member.id, actor=ws.owner)

        assert ws.member.id not in _member_ids(ws)
        assert [r.event for r in ws.rows()] == ["member.removed"]


@pytest.mark.integration
@pytest.mark.django_db
def test_the_person_leaves_every_team_of_the_workspace() -> None:
    # K398.3, request 464 default 6.
    c = crew()
    elsewhere = crew()
    TeamMemberFactory.create(team_id=elsewhere.team_id, person_id=c.leader)

    remove_member.execute(c.workspace_id, c.leader, actor=Actor.person(c.owner))

    assert c.people() == [(c.member, False)]
    assert (c.leader, False) in elsewhere.people()

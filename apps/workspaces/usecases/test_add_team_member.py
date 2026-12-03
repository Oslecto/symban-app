import pytest

from apps.agents.domain.actors import Actor
from apps.dispatches._routing_helpers import Workspace
from apps.workspaces._teams_helpers import crew
from apps.workspaces.domain.exceptions import MemberNotFound, TeamChangeNotAllowed, TeamNotFound
from apps.workspaces.factories import (
    MembershipFactory,
    TeamFactory,
    TeamMemberFactory,
    UserFactory,
)
from apps.workspaces.usecases import add_team_member


def _leader_of_another_team(workspace_id: int) -> int:
    leader = MembershipFactory.create(workspace_id=workspace_id).user_id
    team = TeamFactory.create(workspace_id=workspace_id, name="Dev")
    TeamMemberFactory.create(team=team, person_id=leader, is_leader=True)
    return leader


@pytest.mark.integration
@pytest.mark.django_db
class TestAddTeamMember:
    @pytest.mark.parametrize("who", ["owner", "leader"])
    def test_an_owner_or_a_leader_adds_a_person(self, who: str) -> None:
        c = crew()

        added = add_team_member.execute(
            c.workspace_id, c.team_id, c.outsider, actor=c.as_(getattr(c, who))
        )

        assert added is True
        assert (c.outsider, False) in c.people()

    def test_a_plain_member_of_the_team_may_not(self) -> None:
        c = crew()

        with pytest.raises(TeamChangeNotAllowed):
            add_team_member.execute(c.workspace_id, c.team_id, c.outsider, actor=c.as_(c.member))

        assert len(c.people()) == 2

    def test_a_leader_of_another_team_may_not(self) -> None:
        c = crew()
        second = _leader_of_another_team(c.workspace_id)

        with pytest.raises(TeamChangeNotAllowed):
            add_team_member.execute(c.workspace_id, c.team_id, c.outsider, actor=c.as_(second))

    def test_an_agent_never_does(self) -> None:
        c = crew()

        with pytest.raises(TeamChangeNotAllowed):
            add_team_member.execute(c.workspace_id, c.team_id, c.outsider, actor=Actor.agent(1))

    def test_only_an_active_person_of_the_workspace(self) -> None:
        c = crew()
        stranger = UserFactory.create().pk
        inactive = MembershipFactory.create(
            workspace_id=c.workspace_id, user__is_active=False
        ).user_id

        for person in (stranger, inactive):
            with pytest.raises(MemberNotFound):
                add_team_member.execute(c.workspace_id, c.team_id, person, actor=c.as_(c.owner))

        assert len(c.people()) == 2

    def test_a_team_of_another_workspace_is_not_found(self) -> None:
        c, other = crew(), crew()

        with pytest.raises(TeamNotFound):
            add_team_member.execute(c.workspace_id, other.team_id, c.outsider, actor=c.as_(c.owner))

    def test_idempotent_twice_keeps_one_row_and_one_change(self) -> None:
        ws = Workspace()
        ws.turn(on=True)
        c = crew(ws.id)

        results = [
            add_team_member.execute(ws.id, c.team_id, c.outsider, actor=c.as_(c.leader))
            for _ in range(2)
        ]

        [row] = ws.rows()
        assert results == [True, False]
        assert c.people().count((c.outsider, False)) == 1
        assert row.event == "team.changed"
        assert row.payload["change"]["details"]["added"]["id"] == c.outsider
        assert c.team() == ("Growth", 1)

import pytest

from apps.dispatches._routing_helpers import Workspace
from apps.workspaces._teams_helpers import crew
from apps.workspaces.domain.exceptions import NotInTeam, TeamChangeNotAllowed
from apps.workspaces.usecases import set_team_leader


@pytest.mark.integration
@pytest.mark.django_db
class TestSetTeamLeader:
    @pytest.mark.parametrize("who", ["owner", "leader"])
    def test_an_owner_or_a_leader_marks_a_second_leader(self, who: str) -> None:
        c = crew()

        changed = set_team_leader.execute(
            c.workspace_id, c.team_id, c.member, True, actor=c.as_(getattr(c, who))
        )

        assert changed is True
        assert sorted(c.people()) == sorted([(c.leader, True), (c.member, True)])

    def test_the_last_leader_may_step_down(self) -> None:
        c = crew()

        set_team_leader.execute(c.workspace_id, c.team_id, c.leader, False, actor=c.as_(c.leader))

        assert all(not leads for _, leads in c.people())

    def test_a_plain_member_may_not(self) -> None:
        c = crew()

        with pytest.raises(TeamChangeNotAllowed):
            set_team_leader.execute(
                c.workspace_id, c.team_id, c.member, True, actor=c.as_(c.member)
            )

    def test_only_someone_in_the_team(self) -> None:
        c = crew()

        with pytest.raises(NotInTeam):
            set_team_leader.execute(
                c.workspace_id, c.team_id, c.outsider, True, actor=c.as_(c.owner)
            )

        assert len(c.people()) == 2

    def test_idempotent_twice_is_one_change(self) -> None:
        ws = Workspace()
        ws.turn(on=True)
        c = crew(ws.id)

        results = [
            set_team_leader.execute(ws.id, c.team_id, c.member, True, actor=c.as_(c.owner))
            for _ in range(2)
        ]

        [row] = ws.rows()
        assert results == [True, False]
        assert row.payload["change"]["details"]["leader"]["is_leader"] is True
        assert row.payload["change"]["details"]["leader"]["id"] == c.member

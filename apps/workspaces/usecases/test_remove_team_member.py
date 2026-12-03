import pytest

from apps.dispatches._routing_helpers import Workspace
from apps.workspaces._teams_helpers import crew
from apps.workspaces.domain.exceptions import TeamChangeNotAllowed
from apps.workspaces.usecases import remove_team_member


@pytest.mark.integration
@pytest.mark.django_db
class TestRemoveTeamMember:
    @pytest.mark.parametrize("who", ["owner", "leader"])
    def test_an_owner_or_a_leader_removes_a_person(self, who: str) -> None:
        c = crew()

        removed = remove_team_member.execute(
            c.workspace_id, c.team_id, c.member, actor=c.as_(getattr(c, who))
        )

        assert (removed, c.people()) == (True, [(c.leader, True)])

    def test_a_leader_may_leave_and_the_team_keeps_no_leader(self) -> None:
        c = crew()

        remove_team_member.execute(c.workspace_id, c.team_id, c.leader, actor=c.as_(c.leader))

        assert c.people() == [(c.member, False)]

    def test_a_plain_member_may_not(self) -> None:
        c = crew()

        with pytest.raises(TeamChangeNotAllowed):
            remove_team_member.execute(c.workspace_id, c.team_id, c.leader, actor=c.as_(c.member))

        assert len(c.people()) == 2

    def test_idempotent_twice_is_one_change(self) -> None:
        ws = Workspace()
        ws.turn(on=True)
        c = crew(ws.id)

        results = [
            remove_team_member.execute(ws.id, c.team_id, c.member, actor=c.as_(c.owner))
            for _ in range(2)
        ]

        [row] = ws.rows()
        assert (results, c.people()) == ([True, False], [(c.leader, True)])
        assert row.payload["change"]["details"]["removed"]["id"] == c.member

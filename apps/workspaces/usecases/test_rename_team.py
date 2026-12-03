import pytest

from apps.dispatches._routing_helpers import Workspace
from apps.workspaces._teams_helpers import crew
from apps.workspaces.domain.exceptions import OnlyOwnersManageTeams, TeamNameTaken, TeamNotFound
from apps.workspaces.factories import TeamFactory
from apps.workspaces.usecases import rename_team


@pytest.mark.integration
@pytest.mark.django_db
class TestRenameTeam:
    def test_an_owner_renames_a_team(self) -> None:
        c = crew()

        changed = rename_team.execute(c.workspace_id, c.team_id, "Sales", actor=c.as_(c.owner))

        assert (changed, c.team()) == (True, ("Sales", 1))

    def test_a_leader_may_not(self) -> None:
        c = crew()

        with pytest.raises(OnlyOwnersManageTeams):
            rename_team.execute(c.workspace_id, c.team_id, "Sales", actor=c.as_(c.leader))

        assert c.team() == ("Growth", 0)

    def test_refuses_a_name_another_team_has(self) -> None:
        c = crew()
        TeamFactory.create(workspace_id=c.workspace_id, name="Sales")

        with pytest.raises(TeamNameTaken):
            rename_team.execute(c.workspace_id, c.team_id, "SALES", actor=c.as_(c.owner))

    def test_a_team_of_another_workspace_is_not_found(self) -> None:
        c, other = crew(), crew()

        with pytest.raises(TeamNotFound):
            rename_team.execute(c.workspace_id, other.team_id, "Sales", actor=c.as_(c.owner))

        assert other.team() == ("Growth", 0)

    def test_idempotent_the_same_name_twice_is_one_change(self) -> None:
        ws = Workspace()
        ws.turn(on=True)
        c = crew(ws.id)

        results = [
            rename_team.execute(ws.id, c.team_id, "Sales", actor=c.as_(c.owner)) for _ in range(2)
        ]

        [row] = ws.rows()
        assert (results, c.team()) == ([True, False], ("Sales", 1))
        assert row.payload["change"]["details"] == {"renamed": {"from": "Growth", "to": "Sales"}}

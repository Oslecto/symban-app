import pytest

from apps.agents.domain.actors import Actor
from apps.dispatches._routing_helpers import Workspace
from apps.workspaces._teams_helpers import crew
from apps.workspaces.domain.exceptions import (
    InvalidTeamName,
    OnlyOwnersManageTeams,
    TeamNameTaken,
)
from apps.workspaces.gateways import team_gateway
from apps.workspaces.usecases import create_team


def _names(workspace_id: int) -> list[str]:
    return [team.name for team in team_gateway.list_teams(workspace_id)]


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateTeam:
    def test_an_owner_creates_a_team(self) -> None:
        c = crew()

        team_id = create_team.execute(c.workspace_id, "  Sales  team ", actor=c.as_(c.owner))

        assert _names(c.workspace_id) == ["Growth", "Sales team"]
        assert team_id in {team.pk for team in team_gateway.list_teams(c.workspace_id)}

    @pytest.mark.parametrize("who", ["leader", "member"])
    def test_only_an_owner_creates_one(self, who: str) -> None:
        c = crew()

        with pytest.raises(OnlyOwnersManageTeams):
            create_team.execute(c.workspace_id, "Sales", actor=c.as_(getattr(c, who)))

        assert _names(c.workspace_id) == ["Growth"]

    def test_an_agent_never_does(self) -> None:
        c = crew()

        with pytest.raises(OnlyOwnersManageTeams):
            create_team.execute(c.workspace_id, "Sales", actor=Actor.agent(c.owner))

    def test_an_owner_of_another_workspace_may_not(self) -> None:
        c, other = crew(), crew()

        with pytest.raises(OnlyOwnersManageTeams):
            create_team.execute(c.workspace_id, "Sales", actor=c.as_(other.owner))

    def test_refuses_a_blank_name(self) -> None:
        c = crew()

        with pytest.raises(InvalidTeamName):
            create_team.execute(c.workspace_id, " ", actor=c.as_(c.owner))

    def test_idempotent_a_repeated_submit_makes_one_team_and_one_change(self) -> None:
        ws = Workspace()
        ws.turn(on=True)
        c = crew(ws.id)

        create_team.execute(ws.id, "Sales", actor=c.as_(c.owner))
        with pytest.raises(TeamNameTaken):
            create_team.execute(ws.id, "sales", actor=c.as_(c.owner))

        [row] = ws.rows()
        assert _names(ws.id) == ["Growth", "Sales"]
        assert (row.event, row.payload["change"]["details"]) == ("team.changed", {"created": True})
        assert row.payload["change"]["subject"]["kind"] == "team"

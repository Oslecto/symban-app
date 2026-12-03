import pytest

from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory
from apps.dispatches._routing_helpers import Workspace
from apps.workspaces._teams_helpers import crew
from apps.workspaces.domain.exceptions import OnlyOwnersManageTeams, TeamHasBoards, TeamNotFound
from apps.workspaces.usecases import delete_team


@pytest.mark.integration
@pytest.mark.django_db
class TestDeleteTeam:
    def test_an_owner_deletes_a_team_and_its_people(self) -> None:
        c = crew()

        name = delete_team.execute(c.workspace_id, c.team_id, actor=c.as_(c.owner))

        assert (name, c.team(), c.people()) == ("Growth", None, [])

    def test_a_leader_may_not(self) -> None:
        c = crew()

        with pytest.raises(OnlyOwnersManageTeams):
            delete_team.execute(c.workspace_id, c.team_id, actor=c.as_(c.leader))

        assert c.team() == ("Growth", 0)

    def test_a_team_with_boards_stays_and_names_them(self) -> None:
        # Request 464, default 7; a private board of the team counts too.
        c = crew()
        for name, visibility in (("Notes", BoardVisibility.PRIVATE), ("Ads", BoardVisibility.TEAM)):
            BoardFactory.create(
                workspace_id=c.workspace_id, name=name, visibility=visibility, team_id=c.team_id
            )

        with pytest.raises(TeamHasBoards) as error:
            delete_team.execute(c.workspace_id, c.team_id, actor=c.as_(c.owner))

        assert error.value.board_names == ("Ads", "Notes")
        assert c.team() == ("Growth", 0)

    def test_idempotent_deleting_twice_is_one_change(self) -> None:
        ws = Workspace()
        ws.turn(on=True)
        c = crew(ws.id)

        delete_team.execute(ws.id, c.team_id, actor=c.as_(c.owner))
        with pytest.raises(TeamNotFound):
            delete_team.execute(ws.id, c.team_id, actor=c.as_(c.owner))

        [row] = ws.rows()
        assert row.payload["change"]["details"] == {"deleted": True}
        assert row.payload["change"]["revision"] == 1

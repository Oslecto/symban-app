import pytest

from apps.boards._access_helpers import squad, team
from apps.boards.usecases import get_new_board_teams
from apps.workspaces.factories import TeamMemberFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestGetNewBoardTeams:
    def test_someone_in_one_team_gets_it_preselected(self) -> None:
        t = team()
        s = squad(t)
        squad(t, "Dev")

        choice = get_new_board_teams.execute(t.workspace_id, s.leader)

        assert [c.id for c in choice.teams] == [s.team_id]
        assert choice.preselected == s.team_id

    def test_someone_in_two_teams_chooses(self) -> None:
        t = team()
        growth, dev = squad(t), squad(t, "Dev")
        TeamMemberFactory.create(team_id=dev.team_id, person_id=growth.teammate)

        choice = get_new_board_teams.execute(t.workspace_id, growth.teammate)

        assert [c.name for c in choice.teams] == ["Dev", "Growth"]
        assert choice.preselected is None

    def test_an_owner_sees_every_team_but_is_in_none(self) -> None:
        t = team()
        squad(t)
        squad(t, "Dev")

        choice = get_new_board_teams.execute(t.workspace_id, t.owner)

        assert [c.name for c in choice.teams] == ["Dev", "Growth"]
        assert choice.preselected is None

    def test_someone_in_no_team_gets_none(self) -> None:
        t = team()
        squad(t)

        choice = get_new_board_teams.execute(t.workspace_id, t.member)

        assert (choice.teams, choice.preselected) == ((), None)

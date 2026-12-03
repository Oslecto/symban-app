import pytest

from apps.workspaces.domain.exceptions import InvalidTeamName, TeamHasBoards
from apps.workspaces.domain.teams import (
    MAX_TEAM_NAME_LENGTH,
    can_manage_people,
    normalize_team_name,
)


@pytest.mark.unit
class TestNormalizeTeamName:
    def test_collapses_whitespace_and_strips_the_ends(self) -> None:
        assert normalize_team_name("  Growth \t  team ") == "Growth team"

    def test_rejects_a_blank_name(self) -> None:
        with pytest.raises(InvalidTeamName, match="Team name is required"):
            normalize_team_name("   ")

    def test_rejects_a_name_over_the_limit(self) -> None:
        with pytest.raises(InvalidTeamName, match="at most 80 characters"):
            normalize_team_name("x" * (MAX_TEAM_NAME_LENGTH + 1))

    def test_takes_a_name_at_the_limit(self) -> None:
        name = "x" * MAX_TEAM_NAME_LENGTH

        assert normalize_team_name(name) == name


@pytest.mark.unit
class TestCanManagePeople:
    @pytest.mark.parametrize(
        ("is_owner", "is_leader", "expected"),
        [(True, False, True), (False, True, True), (True, True, True), (False, False, False)],
    )
    def test_owners_and_leaders_manage_a_teams_people(
        self, is_owner: bool, is_leader: bool, expected: bool
    ) -> None:
        assert can_manage_people(is_owner=is_owner, is_leader=is_leader) is expected


@pytest.mark.unit
def test_a_team_with_boards_names_them() -> None:
    error = TeamHasBoards(("Landings", "Notes"))

    assert error.board_names == ("Landings", "Notes")
    assert str(error) == (
        "This team still has boards: Landings, Notes. Change their team or access first."
    )

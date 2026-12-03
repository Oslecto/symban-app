import pytest

from apps.boards.domain.access import (
    BoardVisibility,
    Shape,
    can_access,
    can_manage_access,
    check_removable,
    losing_access,
    preselected_team,
    team_for,
)
from apps.boards.domain.exceptions import LastPrivateMember, TeamRequired


@pytest.mark.unit
class TestCanAccess:
    def test_everyone_in_the_workspace_opens_a_workspace_board(self) -> None:
        assert can_access(BoardVisibility.WORKSPACE, **_nobody) is True

    def test_a_private_board_is_closed_to_who_is_not_its_member(self) -> None:
        assert can_access(BoardVisibility.PRIVATE, **_nobody) is False

    def test_a_member_of_a_private_board_opens_it(self) -> None:
        assert can_access(BoardVisibility.PRIVATE, **{**_nobody, "is_member": True}) is True

    def test_an_owner_opens_a_private_board_without_being_its_member(self) -> None:
        assert can_access(BoardVisibility.PRIVATE, **{**_nobody, "is_owner": True}) is True

    def test_a_team_board_opens_to_the_people_of_its_team(self) -> None:
        assert can_access(BoardVisibility.TEAM, **{**_nobody, "in_team": True}) is True

    def test_a_team_board_is_closed_to_who_is_not_in_its_team(self) -> None:
        assert can_access(BoardVisibility.TEAM, **_nobody) is False

    def test_a_private_board_of_a_team_stays_closed_to_its_plain_members(self) -> None:
        # K398, default 1 of request 464: a private board's team opens it
        # to the team's leaders only.
        assert can_access(BoardVisibility.PRIVATE, **{**_nobody, "in_team": True}) is False

    def test_the_leader_of_its_team_opens_a_private_board(self) -> None:
        leader = {**_nobody, "in_team": True, "is_leader": True}

        assert can_access(BoardVisibility.PRIVATE, **leader) is True


# Who opens nothing but a workspace board: no role, no membership, no team.
_nobody = {"is_owner": False, "is_member": False, "in_team": False, "is_leader": False}


@pytest.mark.unit
class TestBoardVisibility:
    def test_values_are_what_the_database_stores(self) -> None:
        assert [v.value for v in BoardVisibility] == ["workspace", "private", "team"]


@pytest.mark.unit
class TestCanManageAccess:
    def test_the_board_creator_manages_it(self) -> None:
        assert can_manage_access(is_owner=False, is_creator=True, is_leader=False) is True

    def test_a_workspace_owner_manages_every_board(self) -> None:
        assert can_manage_access(is_owner=True, is_creator=False, is_leader=False) is True

    def test_a_leader_of_its_team_manages_it(self) -> None:
        # Request 449, decision 10.
        assert can_manage_access(is_owner=False, is_creator=False, is_leader=True) is True

    def test_anyone_else_only_reads_it(self) -> None:
        assert can_manage_access(is_owner=False, is_creator=False, is_leader=False) is False


@pytest.mark.unit
class TestTeamFor:
    def test_a_team_board_needs_a_team(self) -> None:
        with pytest.raises(TeamRequired, match="Choose a team"):
            team_for(BoardVisibility.TEAM, None)

    def test_a_team_board_keeps_its_team(self) -> None:
        assert team_for(BoardVisibility.TEAM, 4) == 4

    def test_a_private_board_keeps_its_team_or_none(self) -> None:
        assert (team_for(BoardVisibility.PRIVATE, 4), team_for(BoardVisibility.PRIVATE, None)) == (
            4,
            None,
        )

    def test_a_workspace_board_drops_its_team(self) -> None:
        # Review 21861: the database refuses a workspace board with a team.
        assert team_for(BoardVisibility.WORKSPACE, 4) is None


@pytest.mark.unit
class TestCheckRemovable:
    def test_refuses_the_last_member_of_a_private_board(self) -> None:
        with pytest.raises(LastPrivateMember, match="keeps at least one member"):
            check_removable(BoardVisibility.PRIVATE, member_ids=[7], person_id=7)

    def test_removes_one_of_several_members_of_a_private_board(self) -> None:
        check_removable(BoardVisibility.PRIVATE, member_ids=[7, 8], person_id=7)

    def test_removes_the_last_member_of_a_workspace_board(self) -> None:
        # Everyone opens it anyway; members only matter once it is private.
        check_removable(BoardVisibility.WORKSPACE, member_ids=[7], person_id=7)


@pytest.mark.unit
class TestLosingAccess:
    # People 1..6: 1 is an Owner, 2 a member of the board, 3 and 4 are in
    # team A (4 leads it), 5 and 6 in team B (6 leads it).
    everyone = (1, 2, 3, 4, 5, 6)
    a = Shape(BoardVisibility.TEAM, team_members=frozenset({3, 4}), team_leaders=frozenset({4}))

    def _losing(self, before: Shape, after: Shape) -> tuple[int, ...]:
        return losing_access(
            before=before, after=after, everyone=self.everyone, member_ids={2}, owner_ids={1}
        )

    def test_going_private_leaves_out_who_is_neither_member_nor_owner(self) -> None:
        workspace, private = Shape(BoardVisibility.WORKSPACE), Shape(BoardVisibility.PRIVATE)

        assert self._losing(workspace, private) == (3, 4, 5, 6)

    def test_going_to_a_team_keeps_its_people(self) -> None:
        assert self._losing(Shape(BoardVisibility.WORKSPACE), self.a) == (5, 6)

    def test_a_private_board_of_the_team_keeps_its_leaders_only(self) -> None:
        private_a = Shape(
            BoardVisibility.PRIVATE, team_members=frozenset({3, 4}), team_leaders=frozenset({4})
        )

        assert self._losing(self.a, private_a) == (3,)

    def test_moving_to_another_team(self) -> None:
        b = Shape(BoardVisibility.TEAM, team_members=frozenset({5, 6}), team_leaders=frozenset({6}))

        assert self._losing(self.a, b) == (3, 4)

    def test_nobody_when_every_person_stays(self) -> None:
        assert self._losing(Shape(BoardVisibility.PRIVATE), Shape(BoardVisibility.WORKSPACE)) == ()


@pytest.mark.unit
class TestPreselectedTeam:
    # Request 464, default 3: Team is preselected only for someone in
    # exactly one team.
    def test_the_one_team_of_the_person(self) -> None:
        assert preselected_team([4]) == 4

    @pytest.mark.parametrize("teams", [[], [4, 5]])
    def test_none_for_no_team_or_several(self, teams: list[int]) -> None:
        assert preselected_team(teams) is None

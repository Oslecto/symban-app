import pytest

from apps.boards._access_helpers import Team, squad, team
from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory
from apps.boards.gateways import board_access_gateway
from apps.boards.usecases import list_apart_access, set_board_visibility
from apps.workspaces.factories import TeamMemberFactory


def _give(t: Team, visibility: BoardVisibility, team_id: int) -> None:
    set_board_visibility.execute(
        t.workspace_id, t.board_id, visibility, team_id=team_id, actor=t.as_(t.owner)
    )


def _owner(workspace_id: int, person_id: int) -> frozenset[int]:
    return list_apart_access.execute(workspace_id, person_id).owner


def _leader(workspace_id: int, person_id: int) -> frozenset[int]:
    return list_apart_access.execute(workspace_id, person_id).leader


@pytest.mark.integration
@pytest.mark.django_db
class TestOwnerAccess:
    def test_the_private_boards_an_owner_opens_only_as_owner(self) -> None:
        t = team(BoardVisibility.PRIVATE)
        BoardFactory.create(workspace_id=t.workspace_id)

        assert _owner(t.workspace_id, t.owner) == frozenset({t.board_id})

    def test_nothing_for_a_member_of_the_board(self) -> None:
        t = team(BoardVisibility.PRIVATE)

        assert _owner(t.workspace_id, t.creator) == frozenset()

    def test_nothing_for_who_is_not_an_owner(self) -> None:
        t = team(BoardVisibility.PRIVATE)

        assert _owner(t.workspace_id, t.member) == frozenset()


@pytest.mark.integration
@pytest.mark.django_db
class TestOwnerAccessWithTeams:
    """K398.5: an Owner opens a board "as Owner" only when nothing else
    would open it for them."""

    def test_a_team_board_of_a_team_the_owner_is_not_in(self) -> None:
        t = team()
        s = squad(t)
        _give(t, BoardVisibility.TEAM, s.team_id)

        assert _owner(t.workspace_id, t.owner) == frozenset({t.board_id})

    def test_not_a_team_board_of_their_team(self) -> None:
        t = team()
        s = squad(t)
        TeamMemberFactory.create(team_id=s.team_id, person_id=t.owner)
        _give(t, BoardVisibility.TEAM, s.team_id)

        assert _owner(t.workspace_id, t.owner) == frozenset()

    def test_not_a_private_board_of_a_team_they_lead(self) -> None:
        # That one is "Leader access" (the leader set).
        t = team()
        s = squad(t)
        TeamMemberFactory.create(team_id=s.team_id, person_id=t.owner, is_leader=True)
        _give(t, BoardVisibility.PRIVATE, s.team_id)

        assert _owner(t.workspace_id, t.owner) == frozenset()


@pytest.mark.integration
@pytest.mark.django_db
class TestLeaderAccess:
    def test_the_private_boards_of_their_team_a_leader_is_not_on(self) -> None:
        t = team()
        s = squad(t)
        _give(t, BoardVisibility.PRIVATE, s.team_id)

        assert _leader(t.workspace_id, s.leader) == frozenset({t.board_id})

    def test_not_one_they_were_added_to(self) -> None:
        t = team()
        s = squad(t)
        _give(t, BoardVisibility.PRIVATE, s.team_id)
        board_access_gateway.add_member(t.board_id, s.leader)

        assert _leader(t.workspace_id, s.leader) == frozenset()

    def test_not_a_team_board_they_open_as_one_of_the_team(self) -> None:
        t = team()
        s = squad(t)
        _give(t, BoardVisibility.TEAM, s.team_id)

        assert _leader(t.workspace_id, s.leader) == frozenset()

    def test_nothing_for_a_plain_member_of_the_team(self) -> None:
        t = team()
        s = squad(t)
        _give(t, BoardVisibility.PRIVATE, s.team_id)

        assert _leader(t.workspace_id, s.teammate) == frozenset()

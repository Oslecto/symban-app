import pytest
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError

from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory
from apps.workspaces.factories import TeamFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardTeam:
    """K398: the database keeps a board's team consistent with its
    visibility and its workspace, whatever the code above it does."""

    def test_a_team_board_needs_a_team(self) -> None:
        with (
            pytest.raises(IntegrityError, match="board_team_matches_visibility"),
            transaction.atomic(),
        ):
            BoardFactory.create(visibility=BoardVisibility.TEAM)

    def test_a_workspace_board_has_no_team(self) -> None:
        team = TeamFactory.create()

        with (
            pytest.raises(IntegrityError, match="board_team_matches_visibility"),
            transaction.atomic(),
        ):
            BoardFactory.create(
                workspace=team.workspace, visibility=BoardVisibility.WORKSPACE, team=team
            )

    def test_a_private_board_may_have_a_team_or_none(self) -> None:
        team = TeamFactory.create()

        with_team = BoardFactory.create(
            workspace=team.workspace, visibility=BoardVisibility.PRIVATE, team=team
        )
        without = BoardFactory.create(visibility=BoardVisibility.PRIVATE)

        assert (with_team.team_id, without.team_id) == (team.id, None)

    def test_a_board_never_takes_a_team_of_another_workspace(self) -> None:
        team = TeamFactory.create()

        with (
            pytest.raises(IntegrityError, match="board_team_in_its_workspace"),
            transaction.atomic(),
        ):
            BoardFactory.create(visibility=BoardVisibility.TEAM, team=team)

    def test_a_team_with_boards_is_not_deleted(self) -> None:
        # Request 464, default 7: the Teams page asks to move them first.
        team = TeamFactory.create()
        BoardFactory.create(workspace=team.workspace, visibility=BoardVisibility.TEAM, team=team)

        with pytest.raises(ProtectedError):
            team.delete()

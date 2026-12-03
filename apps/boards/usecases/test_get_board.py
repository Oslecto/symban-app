import pytest

from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.usecases import create_board, get_board
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestGetBoard:
    def test_returns_the_board_of_the_workspace(self) -> None:
        workspace = WorkspaceFactory.create()
        created = create_board.execute(workspace.id, BoardData(name="Sales"))

        board = get_board.execute(workspace.id, created.id)

        assert (board.id, board.name) == (created.id, "Sales")

    def test_hides_a_board_of_another_workspace(self) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))

        with pytest.raises(BoardNotFound):
            get_board.execute(WorkspaceFactory.create().id, theirs.id)

    def test_raises_for_a_board_that_does_not_exist(self) -> None:
        with pytest.raises(BoardNotFound):
            get_board.execute(WorkspaceFactory.create().id, 999_999)

import pytest

from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.usecases import create_board, list_columns
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestListColumns:
    def test_returns_the_columns_left_to_right(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))

        columns = list_columns.execute(workspace.id, board.id)

        assert [(c.name, c.position) for c in columns] == [("To do", 0), ("Doing", 1), ("Done", 2)]
        assert {c.board_id for c in columns} == {board.id}

    def test_hides_the_columns_of_another_workspace_board(self) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))

        with pytest.raises(BoardNotFound):
            list_columns.execute(WorkspaceFactory.create().id, theirs.id)

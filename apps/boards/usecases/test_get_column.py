import pytest

from apps.boards._column_helpers import new_board
from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.usecases import get_column
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestGetColumn:
    def test_returns_a_column_of_the_workspace(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()

        column = get_column.execute(workspace_id, todo)

        assert (column.id, column.name, column.board_id) == (todo, "To do", board_id)

    def test_a_column_of_another_workspace_is_not_found(self) -> None:
        _, _, (todo, _, _) = new_board()

        with pytest.raises(ColumnNotFound):
            get_column.execute(WorkspaceFactory.create().id, todo)

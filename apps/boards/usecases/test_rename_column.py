import pytest

from apps.boards._column_helpers import layout, new_board
from apps.boards.domain.exceptions import ColumnNotFound, InvalidColumnName
from apps.boards.usecases import rename_column
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestRenameColumn:
    def test_stores_the_normalized_name(self) -> None:
        workspace_id, board_id, (_, doing, _) = new_board()

        column = rename_column.execute(workspace_id, doing, " In   progress ")

        assert column.name == "In progress"
        assert layout(workspace_id, board_id)[1] == ("In progress", 1)

    def test_replay_lands_in_the_same_state(self) -> None:
        workspace_id, board_id, (_, doing, _) = new_board()

        for _ in range(2):
            rename_column.execute(workspace_id, doing, "In progress")

        assert [name for name, _ in layout(workspace_id, board_id)] == [
            "To do",
            "In progress",
            "Done",
        ]

    def test_rejects_a_blank_name(self) -> None:
        workspace_id, _, (todo, _, _) = new_board()

        with pytest.raises(InvalidColumnName):
            rename_column.execute(workspace_id, todo, "")

    def test_a_column_of_another_workspace_is_not_found(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()

        with pytest.raises(ColumnNotFound):
            rename_column.execute(WorkspaceFactory.create().id, todo, "Mine")

        assert layout(workspace_id, board_id)[0] == ("To do", 0)

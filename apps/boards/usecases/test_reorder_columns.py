import pytest

from apps.boards._column_helpers import check_deferred_constraints, layout, new_board
from apps.boards.domain.exceptions import BoardNotFound, InvalidColumnOrder
from apps.boards.usecases import reorder_columns
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestReorderColumns:
    def test_puts_the_columns_in_the_given_order(self) -> None:
        workspace_id, board_id, (todo, doing, done) = new_board()

        columns = reorder_columns.execute(workspace_id, board_id, [done, todo, doing])

        check_deferred_constraints()
        assert [(c.id, c.position) for c in columns] == [(done, 0), (todo, 1), (doing, 2)]
        assert layout(workspace_id, board_id) == [("Done", 0), ("To do", 1), ("Doing", 2)]

    def test_replay_lands_in_the_same_order(self) -> None:
        workspace_id, board_id, (todo, doing, done) = new_board()

        for _ in range(2):
            reorder_columns.execute(workspace_id, board_id, [doing, done, todo])

        check_deferred_constraints()
        assert layout(workspace_id, board_id) == [("Doing", 0), ("Done", 1), ("To do", 2)]

    def test_rejects_an_order_that_is_not_the_whole_board(self) -> None:
        workspace_id, board_id, (todo, doing, _) = new_board()

        with pytest.raises(InvalidColumnOrder):
            reorder_columns.execute(workspace_id, board_id, [doing, todo])

        assert layout(workspace_id, board_id) == [("To do", 0), ("Doing", 1), ("Done", 2)]

    def test_rejects_a_column_of_another_board(self) -> None:
        workspace_id, board_id, (todo, doing, _) = new_board()
        _, _, (other, _, _) = new_board(workspace_id, name="Ops")

        with pytest.raises(InvalidColumnOrder):
            reorder_columns.execute(workspace_id, board_id, [doing, todo, other])

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        _, board_id, ids = new_board()

        with pytest.raises(BoardNotFound):
            reorder_columns.execute(WorkspaceFactory.create().id, board_id, ids[::-1])

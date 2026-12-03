import pytest

from apps.boards.gateways import board_gateway, column_gateway
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestColumns:
    def test_creates_columns_with_contiguous_positions(self) -> None:
        board = board_gateway.create_board(WorkspaceFactory.create().id, "Dev", "B")

        column_gateway.create_columns(board.id, ["Backlog", "Review", "Ready"])

        columns = column_gateway.list_columns(board.id)
        assert [(c.name, c.position) for c in columns] == [
            ("Backlog", 0),
            ("Review", 1),
            ("Ready", 2),
        ]

    def test_lists_only_the_columns_of_the_board(self) -> None:
        workspace = WorkspaceFactory.create()
        dev = board_gateway.create_board(workspace.id, "Dev", "B")
        sales = board_gateway.create_board(workspace.id, "Sales", "B")
        column_gateway.create_columns(dev.id, ["Backlog"])
        column_gateway.create_columns(sales.id, ["Lead"])

        assert [c.name for c in column_gateway.list_columns(sales.id)] == ["Lead"]

    def test_locks_only_a_column_of_the_workspace(self) -> None:
        workspace = WorkspaceFactory.create()
        board = board_gateway.create_board(workspace.id, "Dev", "B")
        [column] = column_gateway.create_columns(board.id, ["Backlog"])

        assert column_gateway.lock_column(workspace.id, column.id) == column
        assert column_gateway.lock_column(WorkspaceFactory.create().id, column.id) is None

    def test_next_position_is_0_on_a_board_without_columns(self) -> None:
        board = board_gateway.create_board(WorkspaceFactory.create().id, "Dev", "B")

        assert column_gateway.next_position(board.id) == 0

    def test_next_position_follows_the_last_column_of_the_board(self) -> None:
        workspace = WorkspaceFactory.create()
        dev = board_gateway.create_board(workspace.id, "Dev", "B")
        sales = board_gateway.create_board(workspace.id, "Sales", "B")
        column_gateway.create_columns(dev.id, ["Backlog", "Review", "Ready"])
        column_gateway.create_columns(sales.id, ["Lead"])

        assert column_gateway.next_position(dev.id) == 3


@pytest.mark.integration
@pytest.mark.django_db
class TestColumnEdits:
    def _board(self) -> tuple[int, list[int]]:
        board = board_gateway.create_board(WorkspaceFactory.create().id, "Dev", "B")
        columns = column_gateway.create_columns(board.id, ["A", "B", "C"])
        return board.id, [c.id for c in columns]

    def _layout(self, board_id: int) -> list[tuple[str, int]]:
        return [(c.name, c.position) for c in column_gateway.list_columns(board_id)]

    def test_find_column_is_scoped_to_the_workspace(self) -> None:
        board = board_gateway.create_board(WorkspaceFactory.create().id, "Dev", "B")
        (column,) = column_gateway.create_columns(board.id, ["A"])

        assert column_gateway.find_column(board.workspace_id, column.id) == column
        assert column_gateway.find_column(WorkspaceFactory.create().id, column.id) is None

    def test_delete_then_close_gap_keeps_positions_contiguous(self) -> None:
        board_id, (_, b, _) = self._board()

        column_gateway.delete_column(b)
        column_gateway.close_gap(board_id, 1)

        assert self._layout(board_id) == [("A", 0), ("C", 1)]

    def test_set_positions_follows_the_given_order(self) -> None:
        board_id, (a, b, c) = self._board()

        column_gateway.set_positions([c, a, b])

        assert self._layout(board_id) == [("C", 0), ("A", 1), ("B", 2)]


@pytest.mark.integration
@pytest.mark.django_db
class TestColumnRevision:
    def test_starts_at_0_and_counts_each_bump(self) -> None:
        board = board_gateway.create_board(WorkspaceFactory.create().id, "Backlog", "B")
        [column] = column_gateway.create_columns(board.id, ["To do"])

        bumps = [column_gateway.bump_revision(column.id) for _ in range(2)]

        assert bumps == [1, 2]
        assert column_gateway.get_column(column.id).revision == 2


@pytest.mark.integration
@pytest.mark.django_db
class TestListForBoards:
    def test_board_by_board_left_to_right(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        first = board_gateway.create_board(workspace_id, "First", "F")
        second = board_gateway.create_board(workspace_id, "Second", "S")
        column_gateway.create_columns(second.id, ["Later", "Sooner"])
        column_gateway.create_columns(first.id, ["One", "Two"])
        column_gateway.create_columns(board_gateway.create_board(workspace_id, "X", "X").id, ["No"])

        columns = column_gateway.list_for_boards([second.id, first.id])

        assert [(c.board_id, c.name) for c in columns] == [
            (first.id, "One"),
            (first.id, "Two"),
            (second.id, "Later"),
            (second.id, "Sooner"),
        ]

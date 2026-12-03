import pytest

from apps.boards.domain.column_edits import (
    MAX_COLUMN_NAME_LENGTH,
    check_column_order,
    check_removal,
    normalize_column_name,
    order_with_move,
)
from apps.boards.domain.exceptions import (
    BoardNeedsAColumn,
    ColumnHasIntegrations,
    ColumnHasTasks,
    ColumnNotFound,
    InvalidColumnName,
    InvalidColumnOrder,
    InvalidTargetColumn,
)


@pytest.mark.unit
class TestNormalizeColumnName:
    def test_strips_and_collapses_whitespace(self) -> None:
        assert normalize_column_name("  In   review \n") == "In review"

    @pytest.mark.parametrize("name", ["", "  ", "\t\n"])
    def test_rejects_a_blank_name(self, name: str) -> None:
        with pytest.raises(InvalidColumnName, match=r"^Column name is required\.$"):
            normalize_column_name(name)

    def test_accepts_a_name_at_the_limit(self) -> None:
        assert len(normalize_column_name("x" * MAX_COLUMN_NAME_LENGTH)) == 80

    def test_rejects_a_name_over_the_limit(self) -> None:
        with pytest.raises(
            InvalidColumnName, match=r"^Column name must be at most 80 characters\.$"
        ):
            normalize_column_name("x" * 81)


@pytest.mark.unit
class TestCheckColumnOrder:
    def test_accepts_every_column_once_in_a_new_order(self) -> None:
        check_column_order([1, 2, 3], [3, 1, 2])

    @pytest.mark.parametrize(
        "requested",
        [[1, 2], [1, 2, 3, 4], [1, 1, 2], [1, 2, 9]],
        ids=["missing", "extra", "repeated", "foreign"],
    )
    def test_rejects_anything_but_a_permutation(self, requested: list[int]) -> None:
        with pytest.raises(
            InvalidColumnOrder,
            match=r"^Give every column of the board exactly once, in the new order\.$",
        ):
            check_column_order([1, 2, 3], requested)


@pytest.mark.unit
class TestCheckRemoval:
    def test_an_empty_column_needs_no_target(self) -> None:
        check_removal(2, [1, 2, 3], task_count=0, integration_count=0, target_id=None)

    def test_a_column_with_tasks_needs_a_target(self) -> None:
        with pytest.raises(
            ColumnHasTasks,
            match=r"^This column has 2 task\(s\)\. Give a column to move them to\.$",
        ):
            check_removal(2, [1, 2, 3], task_count=2, integration_count=0, target_id=None)

    def test_a_column_with_tasks_and_a_target_on_the_board_is_fine(self) -> None:
        check_removal(2, [1, 2, 3], task_count=2, integration_count=0, target_id=3)

    def test_the_target_must_be_another_column(self) -> None:
        with pytest.raises(InvalidTargetColumn, match="another column"):
            check_removal(2, [1, 2, 3], task_count=2, integration_count=0, target_id=2)

    def test_the_target_must_be_on_the_same_board(self) -> None:
        with pytest.raises(ColumnNotFound):
            check_removal(2, [1, 2, 3], task_count=0, integration_count=0, target_id=9)

    def test_a_column_integrations_send_tasks_to_needs_a_target(self) -> None:
        with pytest.raises(
            ColumnHasIntegrations,
            match=r"^2 integration\(s\) send new tasks to this column\. "
            r"Give a column to send them to instead\.$",
        ):
            check_removal(2, [1, 2, 3], task_count=0, integration_count=2, target_id=None)

    def test_a_column_with_integrations_and_a_target_is_fine(self) -> None:
        check_removal(2, [1, 2, 3], task_count=0, integration_count=2, target_id=3)

    def test_the_last_column_stays(self) -> None:
        with pytest.raises(BoardNeedsAColumn, match=r"^A board needs at least one column\.$"):
            check_removal(1, [1], task_count=0, integration_count=0, target_id=None)


@pytest.mark.unit
class TestOrderWithMove:
    def test_moves_a_column_one_place_left(self) -> None:
        assert order_with_move([1, 2, 3], 3, -1) == [1, 3, 2]

    def test_moves_a_column_one_place_right(self) -> None:
        assert order_with_move([1, 2, 3], 1, 1) == [2, 1, 3]

    @pytest.mark.parametrize(("column_id", "offset"), [(1, -1), (3, 1)])
    def test_none_past_either_end(self, column_id: int, offset: int) -> None:
        assert order_with_move([1, 2, 3], column_id, offset) is None

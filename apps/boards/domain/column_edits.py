"""Rules for editing a board's columns (#13): their names, their order and
when one may be removed. Pure, so the use cases and their MCP tools share
them."""

from collections import Counter
from collections.abc import Sequence

from apps.boards.domain.exceptions import (
    BoardNeedsAColumn,
    ColumnHasIntegrations,
    ColumnHasTasks,
    ColumnNotFound,
    InvalidColumnName,
    InvalidColumnOrder,
    InvalidTargetColumn,
)

# Mirrors `Column.name` (max_length=80).
MAX_COLUMN_NAME_LENGTH = 80


def normalize_column_name(name: str) -> str:
    """Collapse internal whitespace and strip the ends. Raises
    InvalidColumnName when nothing is left or the result is too long.
    Names need not be unique: two "Review" columns are the board's call."""
    normalized = " ".join(name.split())
    if not normalized:
        raise InvalidColumnName("Column name is required.")
    if len(normalized) > MAX_COLUMN_NAME_LENGTH:
        raise InvalidColumnName(f"Column name must be at most {MAX_COLUMN_NAME_LENGTH} characters.")
    return normalized


def check_column_order(current: Sequence[int], requested: Sequence[int]) -> None:
    """A reorder names every column of the board once, so the result is
    the whole board and a replay ends in the same order. Raises
    InvalidColumnOrder otherwise."""
    if Counter(requested) != Counter(current):
        raise InvalidColumnOrder("Give every column of the board exactly once, in the new order.")


def check_removal(
    column_id: int,
    board_column_ids: Sequence[int],
    *,
    task_count: int,
    integration_count: int,
    target_id: int | None,
) -> None:
    """Whether the column may go. A board keeps at least one column; tasks
    are never deleted with their column, so a column that holds any needs a
    target column of the same board to move them to.

    Integrations (K134) that send new tasks to the column need the target
    too: it becomes their destination.

    Raises BoardNeedsAColumn, ColumnNotFound (target not on the board),
    InvalidTargetColumn (target is the column itself), ColumnHasTasks or
    ColumnHasIntegrations.
    """
    if len(board_column_ids) == 1:
        raise BoardNeedsAColumn("A board needs at least one column.")
    if target_id is not None:
        if target_id == column_id:
            raise InvalidTargetColumn("Move the tasks to another column, not the one removed.")
        if target_id not in board_column_ids:
            raise ColumnNotFound()
    elif task_count:
        raise ColumnHasTasks(
            f"This column has {task_count} task(s). Give a column to move them to."
        )
    elif integration_count:
        raise ColumnHasIntegrations(
            f"{integration_count} integration(s) send new tasks to this column. "
            "Give a column to send them to instead."
        )


def order_with_move(ids: Sequence[int], column_id: int, offset: int) -> list[int] | None:
    """The whole board order with one column moved `offset` places (-1 is
    left), for the "Move left/right" buttons: they post a full order, which
    reorder_columns can replay. None when the move would leave the board."""
    index = list(ids).index(column_id)
    target = index + offset
    if not 0 <= target < len(ids):
        return None
    order = [i for i in ids if i != column_id]
    order.insert(target, column_id)
    return order

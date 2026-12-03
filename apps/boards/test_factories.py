import pytest
from django.db import connection

from apps.boards.factories import BoardFactory, ColumnFactory
from apps.boards.usecases import add_column


@pytest.mark.integration
@pytest.mark.django_db
class TestColumnFactory:
    def test_numbers_each_board_from_zero(self) -> None:
        board, other = BoardFactory.create(), BoardFactory.create()
        columns = [ColumnFactory.create(board=b) for b in (board, other, board)]

        assert [c.position for c in columns] == [0, 0, 1]

    def test_add_column_after_the_factory_takes_a_free_position(self) -> None:
        """K298: a position from a test-run counter collided with the one
        add_column picks (the column count), depending on test order."""
        ColumnFactory.reset_sequence(1)
        column = ColumnFactory.create()

        added = add_column.execute(column.board.workspace_id, column.board_id, "QA")

        # The constraint is deferred: check it now, not at teardown.
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        assert (column.position, added.position) == (0, 1)

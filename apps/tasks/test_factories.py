import pytest

from apps.boards.factories import ColumnFactory
from apps.tasks.factories import TaskFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestTaskFactory:
    def test_numbers_each_column_from_zero(self) -> None:
        column, other = ColumnFactory.create(), ColumnFactory.create()
        tasks = [TaskFactory.create(column=c) for c in (column, other, column)]

        assert [t.position for t in tasks] == [0, 0, 1]

import pytest

from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.factories import ColumnFactory
from apps.boards.models import Column
from apps.boards.usecases import set_column_trigger
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestSetColumnTrigger:
    def test_marks_and_unmarks_a_column_as_trigger(self) -> None:
        column = ColumnFactory.create()
        workspace_id = column.board.workspace_id

        on = set_column_trigger.execute(workspace_id, column.id, is_trigger=True)
        assert (on.id, on.is_trigger) == (column.id, True)
        assert Column.objects.get(pk=column.pk).is_trigger is True

        set_column_trigger.execute(workspace_id, column.id, is_trigger=False)
        assert Column.objects.get(pk=column.pk).is_trigger is False

    def test_idempotent_marking_twice_keeps_it_marked(self) -> None:
        column = ColumnFactory.create()

        for _ in range(2):
            set_column_trigger.execute(column.board.workspace_id, column.id, is_trigger=True)

        assert Column.objects.get(pk=column.pk).is_trigger is True

    def test_a_column_of_another_workspace_is_not_found(self) -> None:
        column = ColumnFactory.create()

        with pytest.raises(ColumnNotFound):
            set_column_trigger.execute(WorkspaceFactory.create().id, column.id, is_trigger=True)

        assert Column.objects.get(pk=column.pk).is_trigger is False

"""list_card_fields (K257.3): what the open card's Fields editors show."""

import pytest

from apps.boards.domain.card_fields import FieldInput, FieldSpec, FieldType
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns, set_board_fields
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.domain.field_values import CardField
from apps.tasks.usecases import create_task, get_task, list_card_fields, update_task
from apps.workspaces.factories import WorkspaceFactory, a_person

FIELDS = [
    FieldInput(name="Deadline", type="date"),
    FieldInput(name="Notes", type="long_text"),
    FieldInput(name="Risk", type="select", options=("Low", "High")),
]


def _task(workspace_id: int, fields: list[FieldInput]) -> int:
    board = create_board.execute(workspace_id, BoardData(name="Sales"))
    set_board_fields.execute(workspace_id, board.id, fields, actor=a_person())
    column = list_columns.execute(workspace_id, board.id)[0]
    return create_task.execute(workspace_id, column.id, TaskData(title="Call"), actor=a_person()).id


@pytest.mark.integration
@pytest.mark.django_db
class TestListCardFields:
    def test_active_fields_in_order_with_their_stored_values(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        task_id = _task(workspace_id, FIELDS)
        update_task.execute(
            workspace_id,
            task_id,
            TaskEdit(fields={"deadline": "2026-11-28", "notes": "Line 1\nLine 2"}),
            actor=a_person(),
        )

        fields = list_card_fields.execute(workspace_id, task_id)

        assert fields.rail == (
            CardField(FieldSpec("deadline", "Deadline", FieldType.DATE), "2026-11-28"),
            CardField(FieldSpec("risk", "Risk", FieldType.SELECT, options=("Low", "High")), ""),
        )
        assert fields.long == (
            CardField(FieldSpec("notes", "Notes", FieldType.LONG_TEXT), "Line 1\nLine 2"),
        )
        assert fields.find("risk") == fields.rail[1]
        assert fields.find("notes") == fields.long[0]
        assert fields.find("nope") is None

    def test_an_archived_field_is_left_out(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        task_id = _task(workspace_id, FIELDS)
        update_task.execute(
            workspace_id, task_id, TaskEdit(fields={"deadline": "2026-11-28"}), actor=a_person()
        )
        board_id = get_task.execute(workspace_id, task_id).board_id
        set_board_fields.execute(workspace_id, board_id, FIELDS[1:], actor=a_person())

        fields = list_card_fields.execute(workspace_id, task_id)

        assert [field.spec.key for field in fields.rail] == ["risk"]

    def test_a_board_without_fields_has_none(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        task_id = _task(workspace_id, [])

        fields = list_card_fields.execute(workspace_id, task_id)

        assert (fields.rail, fields.long) == ((), ())

    def test_a_task_of_another_workspace_is_not_found(self) -> None:
        task_id = _task(WorkspaceFactory.create().id, FIELDS)

        with pytest.raises(TaskNotFound):
            list_card_fields.execute(WorkspaceFactory.create().id, task_id)

"""Card field values for the board card's chips (K257.4), set the way a
person sets them: Board settings, then the card."""

from collections.abc import Mapping

from apps.boards.domain.card_fields import FieldInput
from apps.boards.usecases import set_board_fields
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.usecases import update_task
from apps.workspaces.factories import a_person

DEADLINE = FieldInput(name="Deadline", type="date", on_card=True)
PR_LINK = FieldInput(name="PR link", type="url", on_card=True)
RISK = FieldInput(name="Risk", type="select", options=("Low", "High"), on_card=True)
NOTES = FieldInput(name="Notes", type="text")


def with_fields(workspace_id: int, board_id: int, *fields: FieldInput) -> None:
    set_board_fields.execute(workspace_id, board_id, fields, actor=a_person())


def fill(workspace_id: int, task_id: int, values: Mapping[str, object]) -> None:
    update_task.execute(workspace_id, task_id, TaskEdit(fields=values), actor=a_person())

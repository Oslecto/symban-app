"""Test helper (K276): a board with card fields and a task per kind of value."""

from dataclasses import dataclass

from apps.boards._column_helpers import new_board
from apps.boards.domain.card_fields import FieldInput
from apps.boards.usecases import set_board_fields
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task, update_task
from apps.workspaces.factories import a_person


@dataclass(frozen=True)
class FieldBoard:
    workspace_id: int
    board_id: int
    column_ids: list[int]
    high: int  # task ids, in id order
    low: int
    blank: int
    archived_field: int  # its only value is in the archived field "old"


def field_board(workspace_id: int | None = None) -> FieldBoard:
    """Fields Risk (select Low/High), Estimate (number), Due (date), PR
    (link) and Old (text, archived). `high`: High, 10, Nov 30, a PR.
    `low`: Low, 9. `blank`: nothing. `archived_field`: only Old. All in the first column,
    of a new workspace unless `workspace_id` is given."""
    workspace_id, board_id, columns = new_board(workspace_id)
    person = a_person()
    fields = [
        FieldInput(name="Risk", type="select", options=("Low", "High")),
        FieldInput(name="Estimate", type="number"),
        FieldInput(name="Due", type="date"),
        FieldInput(name="PR", type="url"),
    ]
    set_board_fields.execute(
        workspace_id, board_id, [*fields, FieldInput(name="Old", type="text")], actor=person
    )
    values: list[dict[str, object]] = [
        {"risk": "High", "estimate": 10, "due": "2026-11-30", "pr": "https://x.io/pull/1"},
        {"risk": "Low", "estimate": 9},
        {},
        {"old": "kept"},
    ]
    ids = []
    for n, fields_of in enumerate(values):
        task = create_task.execute(workspace_id, columns[0], TaskData(title=f"T{n}"), actor=person)
        if fields_of:
            update_task.execute(workspace_id, task.id, TaskEdit(fields=fields_of), actor=person)
        ids.append(task.id)
    set_board_fields.execute(workspace_id, board_id, fields, actor=person)
    return FieldBoard(workspace_id, board_id, columns, *ids)

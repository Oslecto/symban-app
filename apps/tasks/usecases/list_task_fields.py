from collections import defaultdict

from apps.boards.domain.card_fields import FieldType
from apps.boards.gateways import board_gateway
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.domain.field_values import value_json
from apps.tasks.gateways import field_value_gateway, task_gateway

Values = dict[str, str | int | float]


def _by_task(board_id: int, task_id: int | None = None) -> dict[int, Values]:
    values: dict[int, Values] = defaultdict(dict)
    for row in field_value_gateway.active_values(board_id, task_id=task_id):
        values[row.task_id][row.field.key] = value_json(FieldType(row.field.type), row.value)
    return dict(values)


def execute(workspace_id: int, board_id: int) -> dict[int, Values]:
    """The card field values of a board's tasks (K257.2), by task id, each
    by key in the board's field order: only filled values of active
    fields, so a task with none is left out. One query for the board.
    Raises BoardNotFound for a board outside the workspace. Read-only, so
    it takes no actor.

    Read next to list_tasks and get_board by their MCP tools."""
    board_gateway.get_board(workspace_id, board_id)
    return _by_task(board_id)


def for_task(workspace_id: int, task_id: int) -> Values:
    """One task's values, as execute reads them: what get_task, and
    update_task and create_task when they set some, answer. Raises
    TaskNotFound, also for a task of another workspace."""
    board_id = task_gateway.find_board_id(workspace_id, task_id)
    if board_id is None:
        raise TaskNotFound()
    return _by_task(board_id, task_id).get(task_id, {})

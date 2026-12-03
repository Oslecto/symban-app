from typing import TYPE_CHECKING

from apps.agents.domain.actors import Actor
from apps.boards.gateways import column_gateway
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import publish_task_event
from apps.tasks.domain.activity import ActivityKind, Payload, named
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.gateways import activity_gateway, task_gateway
from apps.tasks.usecases._timeline import activity_entry

if TYPE_CHECKING:
    from apps.boards.models import Column
    from apps.tasks.models import Task


def lock_for_archive(workspace_id: int, task_id: int) -> tuple["Task", "Column"]:
    """The task and its column, with every column of its board locked first
    (the order move_task and create_task lock in, so they queue up instead
    of deadlocking): archiving and restoring shift positions in the column.
    Raises TaskNotFound, also for a task of another workspace."""
    board_id = task_gateway.find_board_id(workspace_id, task_id)
    locked = column_gateway.lock_board_columns(board_id) if board_id is not None else []
    columns = {c.id: c for c in locked}
    # Locked after its board's columns; one task gone meanwhile is missing too.
    task = task_gateway.lock_task(workspace_id, task_id) if columns else None
    if task is None:
        raise TaskNotFound()
    return task, columns[task.column_id]


def record_archive_change(
    task_id: int,
    column: "Column",
    actor: Actor,
    *,
    archived: bool,
    with_parent: "Task | None" = None,
) -> int:
    """The "archived" or "unarchived" entry and its webhook event for one
    task; `with_parent` names the parent a subtask went or came back with
    (K54.2). Returns the task id."""
    payload: Payload = {"column": named(column.id, column.name)}
    if with_parent is not None:
        payload["with_parent"] = named(with_parent.pk, with_parent.title)
    kind, event = (
        (ActivityKind.ARCHIVED, DispatchEvent.TASK_ARCHIVED)
        if archived
        else (ActivityKind.UNARCHIVED, DispatchEvent.TASK_UNARCHIVED)
    )
    entry = activity_gateway.record(task_id, kind, actor, payload=payload)
    publish_task_event.execute(actor, event, task_id, activity=activity_entry(entry))
    return task_id

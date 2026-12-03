from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.usecases import check_acting_board
from apps.tasks.gateways import task_gateway
from apps.tasks.usecases._archive import lock_for_archive, record_archive_change
from apps.tasks.usecases._live import task_changed
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.tasks.models import Task


@user_action("unarchive_task")
def execute(workspace_id: int, task_id: int, *, actor: Actor) -> tuple["Task", tuple[int, ...]]:
    """Restore an archived task of the caller's workspace, as `actor`
    (#20): it goes back to its column, at the bottom (its old place may be
    taken), with an "unarchived" timeline entry.

    A parent brings back the subtasks archived with it (K54.2), and only
    those: one archived before it stays archived. Returns the task and the
    ids of the subtasks this call restored.

    Mirror state: restoring a task that is on the board changes nothing and
    writes no entry, so a replay is safe.

    Shared by the task modal's and the "Archived" list's Restore buttons and
    the MCP `unarchive_task` tool. Raises TaskNotFound (also for a task of
    another workspace).
    """
    with transaction.atomic():
        task, column = lock_for_archive(workspace_id, task_id)
        check_acting_board.execute(actor, column.board_id)
        cascaded: tuple[int, ...] = ()
        if task.archived_at is not None:
            task_gateway.unarchive_task(task_id)
            record_archive_change(task_id, column, actor, archived=False)
            cascaded = tuple(
                _restore_with(subtask, task, actor)
                for subtask in task_gateway.list_archived_with(task_id)
            )
            task_changed(task_id)
        return task_gateway.get_task(task_id), cascaded


def _restore_with(subtask: "Task", parent: "Task", actor: Actor) -> int:
    task_gateway.unarchive_task(subtask.pk)
    return record_archive_change(
        subtask.pk, subtask.column, actor, archived=False, with_parent=parent
    )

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


@user_action("archive_tasks")
def execute(workspace_id: int, task_id: int, *, actor: Actor) -> tuple["Task", tuple[int, ...]]:
    """Archive a task of the caller's workspace, as `actor` (#20): it leaves
    the board, list_tasks and the "Waiting on you" counter, keeps its column,
    timeline and assignees, and the tasks below it move up.

    A parent takes its subtasks still on the board with it (K54.2), each
    with its own "archived" entry, marked as archived with it so restoring
    the parent brings back those and not the ones archived before. Returns
    the task and the ids of the subtasks this call archived.

    Mirror state (CLAUDE.md, "Idempotency"): the call names the final state,
    so archiving an archived task changes nothing, cascades nothing and
    writes no second "archived" timeline entry.

    Shared by the task modal's Archive button and, task by task, the MCP
    `archive_tasks` tool (K203.1). Raises TaskNotFound (also for a task of another workspace).
    """
    with transaction.atomic():
        task, column = lock_for_archive(workspace_id, task_id)
        check_acting_board.execute(actor, column.board_id)
        cascaded: tuple[int, ...] = ()
        if task.archived_at is None:
            task_gateway.archive_task(task_id)
            record_archive_change(task_id, column, actor, archived=True)
            cascaded = tuple(
                _archive_with(subtask, task, actor)
                for subtask in task_gateway.list_unarchived_subtasks(task_id)
            )
            task_changed(task_id)
        return task_gateway.get_task(task_id), cascaded


def _archive_with(subtask: "Task", parent: "Task", actor: Actor) -> int:
    # Its column is locked already: a subtask is on its parent's board.
    task_gateway.archive_task(subtask.pk, archived_with=parent.pk)
    return record_archive_change(
        subtask.pk, subtask.column, actor, archived=True, with_parent=parent
    )

from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.domain.subtasks import ParentOption, parent_options
from apps.tasks.gateways import task_gateway
from core.user_action import user_action


@user_action("list_tasks")
def execute(workspace_id: int, task_id: int) -> list[ParentOption]:
    """What the task modal's Parent picker offers (K54.4): the tasks of the
    task's board, on the board, that are not subtasks. Nothing for a task
    that has a parent (it shows "Remove from parent") or subtasks (one
    level deep). Read-only, so it takes no actor; an agent reads the same
    from list_tasks (`parent_id`, `progress`).

    Raises TaskNotFound, also for a task of another workspace.
    """
    task = task_gateway.find_task(workspace_id, task_id)
    if task is None:
        raise TaskNotFound()
    if task.parent_id is not None or task_gateway.has_subtasks(task.pk):
        return []
    board = [
        ParentOption(t.pk, t.title, is_subtask=t.parent_id is not None)
        for t in task_gateway.list_tasks(task.column.board_id)
    ]
    return parent_options(task.pk, board)

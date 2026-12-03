from apps.boards.gateways import column_gateway
from apps.tasks.domain.dependencies import DependencyOption, OptionGroup, dependency_options
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.gateways import dependency_gateway, task_gateway
from apps.tasks.usecases._dependencies import dependency_end
from core.user_action import user_action


@user_action("list_tasks")
def execute(workspace_id: int, task_id: int) -> tuple[OptionGroup, ...]:
    """What the detail's "Add dependency…" picker offers (K212): the open
    tasks of the task's board, grouped by column left to right, but the
    task itself, its parent, those in the last column and those it already
    depends on. Read-only, so it takes no actor; an agent reads the same
    from list_tasks.

    Raises TaskNotFound, also for a task of another workspace.
    """
    task = task_gateway.find_task(workspace_id, task_id)
    if task is None:
        raise TaskNotFound()
    columns = {column.pk: column for column in column_gateway.list_columns(task.column.board_id)}
    done_column_id = list(columns)[-1]
    board = [
        DependencyOption(
            id=row.pk,
            key=row.key,
            title=row.title,
            column_name=columns[row.column_id].name,
            column_position=columns[row.column_id].position,
            done=row.column_id == done_column_id,
        )
        for row in task_gateway.list_tasks(task.column.board_id)
    ]
    return dependency_options(dependency_end(task), dependency_gateway.list_ids(task.pk), board)

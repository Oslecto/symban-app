from apps.boards.gateways import board_gateway
from apps.tasks.domain.dependencies import waiting_keys
from apps.tasks.usecases._dependencies import board_dependencies
from apps.tasks.usecases._subtasks import last_column_id


def execute(workspace_id: int, board_id: int) -> dict[int, tuple[str, ...]]:
    """Every blocked task of one board of the caller's workspace, archived
    ones included, by id: the keys of its dependencies not in the last
    column yet, in the order added (K212.3). A task that is not blocked is
    left out. A fixed number of queries for the whole board. Raises
    BoardNotFound for a board outside the workspace. Read-only, so it takes
    no actor.

    Read next to list_tasks by the MCP `list_tasks` tool, like
    list_task_assignees.
    """
    board_gateway.get_board(workspace_id, board_id)
    dependencies = board_dependencies(board_id, last_column_id(board_id))
    blocked = {task_id: waiting_keys(rows) for task_id, rows in dependencies.items()}
    return {task_id: keys for task_id, keys in blocked.items() if keys}

from apps.boards.gateways import board_gateway
from apps.tasks.domain.subtasks import Progress, progress
from apps.tasks.gateways import approval_gateway
from apps.tasks.usecases._subtasks import board_subtasks, last_column_id


def execute(workspace_id: int, board_id: int) -> dict[int, Progress]:
    """The progress of every parent of one board of the caller's workspace
    (K54), by parent id, archived parents and subtasks included. Raises
    BoardNotFound for a board outside it. Read-only, so it takes no actor.

    Read next to list_tasks by the MCP `list_tasks` tool, which returns
    models, not cards; the board view reads progress from its cards.
    """
    board_gateway.get_board(workspace_id, board_id)
    waiting_ids = {r.task_id for r in approval_gateway.open_for_board(board_id)}
    result: dict[int, Progress] = {}
    for parent_id, subtasks in board_subtasks(
        board_id, waiting_ids, last_column_id(board_id)
    ).items():
        parent_progress = progress(subtasks)
        assert parent_progress is not None  # Only parents with subtasks are listed.
        result[parent_id] = parent_progress
    return result

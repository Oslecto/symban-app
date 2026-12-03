from apps.boards.gateways import board_gateway
from apps.tasks.domain.exceptions import TaskKeyNotFound
from apps.tasks.gateways import task_gateway


def execute(workspace_id: int, board_id: int, key: str) -> int:
    """The id of the task with that key on a board of the caller's
    workspace (K68): how the MCP `get_task` finds a card by "K68". People
    see the key on the card instead. Read-only, so it takes no actor.

    Raises BoardNotFound, also for a board of another workspace, and
    TaskKeyNotFound, which names the key and the board.
    """
    board = board_gateway.get_board(workspace_id, board_id)
    task_id = task_gateway.find_task_id_by_key(board.id, key)
    if task_id is None:
        raise TaskKeyNotFound(key, board.name)
    return task_id

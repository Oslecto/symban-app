from apps.boards.gateways import board_gateway
from core.user_action import user_action


@user_action("get_board_version")
def execute(workspace_id: int, board_id: int) -> str:
    """The key of the board's public version URL (K284), made on the first
    call and the same on every call after it (compare and set in the
    gateway). Making it is no change anyone sees, so it takes no actor and
    writes no entry; only rotating it does (K284.2).

    Agents get the URL as get_board_version's `watch_url`. Raises
    BoardNotFound, also for a board of another workspace."""
    board = board_gateway.get_board(workspace_id, board_id)
    return board.watch_key or board_gateway.ensure_watch_key(board.pk)

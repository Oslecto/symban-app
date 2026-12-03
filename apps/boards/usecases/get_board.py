from typing import TYPE_CHECKING

from apps.boards.gateways import board_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.boards.models import Board


@user_action("get_board")
def execute(workspace_id: int, board_id: int) -> "Board":
    """One board of the caller's workspace; raises BoardNotFound otherwise.
    Read-only, so it takes no actor.

    Shared by the board view and the MCP `get_board` tool (#10).
    """
    return board_gateway.get_board(workspace_id, board_id)

from typing import TYPE_CHECKING

from apps.boards.gateways import board_gateway, column_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.boards.models import Column


@user_action("get_board")
def execute(workspace_id: int, board_id: int) -> list["Column"]:
    """The columns of one board of the caller's workspace, left to right.
    Raises BoardNotFound for a board outside the workspace. Read-only, so it
    takes no actor.

    Shared by the board view and the MCP `get_board` tool (#10).
    """
    board_gateway.get_board(workspace_id, board_id)
    return column_gateway.list_columns(board_id)

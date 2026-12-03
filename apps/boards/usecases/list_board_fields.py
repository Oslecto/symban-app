from apps.boards.domain.card_fields import FieldSpec
from apps.boards.gateways import board_field_gateway, board_gateway
from core.user_action import user_action


@user_action("get_board")
def execute(workspace_id: int, board_id: int) -> tuple[FieldSpec, ...]:
    """A board's active card fields, in order (K257): Board settings and
    the MCP `get_board` tool. Raises BoardNotFound, also for a board of
    another workspace."""
    board_gateway.get_board(workspace_id, board_id)
    return board_field_gateway.list_fields(board_id)

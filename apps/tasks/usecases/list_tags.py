from apps.boards.gateways import board_gateway
from apps.tasks.domain.tags import TagSummary
from apps.tasks.gateways import tag_gateway
from core.user_action import user_action


@user_action("list_tags")
def execute(workspace_id: int, board_id: int) -> list[TagSummary]:
    """The tags of one board of the caller's workspace, in creation order,
    each with how many tasks carry it. Raises BoardNotFound for a board
    outside the workspace. Read-only, so it takes no actor.
    """
    board_gateway.get_board(workspace_id, board_id)
    return tag_gateway.list_for_board(board_id)

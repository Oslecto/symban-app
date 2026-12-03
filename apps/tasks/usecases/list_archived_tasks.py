from typing import TYPE_CHECKING

from apps.boards.gateways import board_gateway
from apps.tasks.gateways import task_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.tasks.models import Task


@user_action("list_tasks")
def execute(workspace_id: int, board_id: int) -> list["Task"]:
    """The archived tasks of one board of the caller's workspace (#20),
    most recently archived first, each with its column loaded. Raises
    BoardNotFound for a board outside the workspace. Read-only, so it takes
    no actor.

    The board's "Archived" list; agents read the same tasks with the MCP
    `list_tasks` tool and `include_archived`.
    """
    board_gateway.get_board(workspace_id, board_id)
    return task_gateway.list_archived(board_id)

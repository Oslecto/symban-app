from django.utils import timezone

from apps.boards.gateways import board_gateway
from apps.tasks.domain.stalled import TaskActivity
from apps.tasks.gateways import task_gateway
from apps.tasks.usecases._stalled import layout_stalled


def execute(workspace_id: int, board_id: int) -> dict[int, TaskActivity]:
    """Every task of one board of the caller's workspace, archived ones
    included, by id: its last activity and whether its working agent looks
    stuck (K70). Raises BoardNotFound for a board outside it. Read-only, so
    it takes no actor.

    Read next to list_tasks by the MCP `list_tasks` tool, which returns
    models, not cards; the board view reads both from its cards.
    """
    board_gateway.get_board(workspace_id, board_id)
    now = timezone.now()
    return {
        task_id: TaskActivity(last_activity_at, layout_stalled(working, last_activity_at, now))
        for task_id, _, _, last_activity_at, working in task_gateway.board_layout(board_id)
    }

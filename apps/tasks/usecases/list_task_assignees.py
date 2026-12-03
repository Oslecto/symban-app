from collections import defaultdict

from apps.boards.gateways import board_gateway
from apps.tasks.domain.cards import CardAssignee
from apps.tasks.gateways import assignee_gateway
from apps.tasks.usecases._assignees import card_assignee


def execute(workspace_id: int, board_id: int) -> dict[int, tuple[CardAssignee, ...]]:
    """Every task of one board of the caller's workspace with someone on
    it, archived ones included, by id: its people and agents, each agent
    with its own status, in assignment order (K203.4). A task with nobody
    is left out. One query for the whole board. Raises BoardNotFound for a
    board outside the workspace. Read-only, so it takes no actor.

    Read next to list_tasks by the MCP `list_tasks` tool, like
    list_task_activity.
    """
    board_gateway.get_board(workspace_id, board_id)
    assignees: dict[int, list[CardAssignee]] = defaultdict(list)
    for row in assignee_gateway.list_for_board(board_id):
        assignees[row.task_id].append(card_assignee(row))
    return {task_id: tuple(rows) for task_id, rows in assignees.items()}

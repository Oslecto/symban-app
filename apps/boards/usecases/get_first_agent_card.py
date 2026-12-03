from apps.boards.domain.board_build import FirstCard
from apps.tasks.gateways import activity_gateway
from core.user_action import user_action


# An agent reads the same thing over MCP: a card's timeline, with who
# wrote each entry, is list_activity.
@user_action("list_activity")
def execute(workspace_id: int, board_id: int) -> FirstCard | None:
    """The card of the board's first agent entry, the one the onboarding's
    live list links to (K320.3), read-only; None until an agent wrote on
    one of the board's cards."""
    entry = activity_gateway.first_agent_entry(workspace_id, board_id=board_id)
    if entry is None:
        return None
    return FirstCard(task_id=entry.task_id, key=entry.task.key, title=entry.task.title)

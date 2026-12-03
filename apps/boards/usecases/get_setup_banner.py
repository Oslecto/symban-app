from apps.agents.gateways import workspace_token_gateway
from apps.boards.domain.setup_banner import FirstWrite, SetupBanner, setup_banner
from apps.tasks.gateways import activity_gateway
from core.user_action import user_action


# An agent reads the same thing over MCP: whether any agent wrote is
# get_board_summary's `last_agent_activity_at` per board, the first card
# is in list_activity, and an agent calling either is connected.
@user_action("get_board_summary", "list_activity")
def execute(workspace_id: int, since: int | None = None) -> SetupBanner | None:
    """The setup banner the board shows (K320), read-only. `since`: the
    open page's timeline cursor on a live poll, None on a full load."""
    entry = activity_gateway.first_agent_entry(workspace_id)
    # Read even when an agent already wrote: the board page then costs the
    # same number of queries in every workspace.
    connected = workspace_token_gateway.has_live_credential(workspace_id)
    first = (
        None
        if entry is None
        else FirstWrite(
            activity_id=entry.pk,
            task_id=entry.task_id,
            board_id=entry.task.board_id,
            key=entry.task.key,
        )
    )
    return setup_banner(first, connected=connected, since=since)

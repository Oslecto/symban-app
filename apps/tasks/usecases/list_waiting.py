from collections.abc import Collection

from apps.boards.gateways import board_gateway
from apps.tasks.domain.waiting import WaitingOnYou, WaitingTask
from apps.tasks.gateways import approval_gateway
from apps.tasks.usecases._waiting import recipients, waiting_request
from apps.tasks.usecases.list_answered import check_agent
from core.user_action import user_action


@user_action("list_waiting")
def execute(
    workspace_id: int,
    board_id: int | None = None,
    agent_id: int | None = None,
    *,
    within: "Collection[int] | None",
) -> WaitingOnYou:
    """The tasks blocked on a human (#24): one entry per task with an open
    approval request, with that request, oldest first. Superseded and
    answered requests never count. Only one board's with `board_id`
    (BoardNotFound for a board outside the workspace), only those
    `agent_id` asked (K67; WaitingAgentNotFound outside the workspace).
    Only the boards `within` when given (K395.2: the boards an MCP
    credential reaches). `within` has no default (K395.4): a caller always says which boards it
    may show, None only for every board of the workspace.
    Read-only, so it takes no actor. The answered ones: list_answered.

    Shared by the top-bar counter, the switcher badges and the MCP
    `list_waiting` tool.
    """
    if board_id is not None:
        board_gateway.get_board(workspace_id, board_id)
    check_agent(workspace_id, agent_id)
    requests = approval_gateway.open_in_workspace(workspace_id, board_id, agent_id, within=within)
    to = recipients(workspace_id, requests)
    return WaitingOnYou(
        tuple(
            WaitingTask(
                board_id=request.task.column.board_id,
                board_name=request.task.column.board.name,
                task_id=request.task_id,
                task_key=request.task.key,
                task_title=request.task.title,
                request=waiting_request(request, to=to.get(request.pk)),
                asked_at=request.created_at,
            )
            for request in requests
        )
    )

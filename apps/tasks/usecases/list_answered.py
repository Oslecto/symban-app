from collections.abc import Collection

from django.utils.timezone import now

from apps.agents.gateways import agent_gateway
from apps.boards.gateways import board_gateway
from apps.tasks.domain.answered import (
    DEFAULT_ANSWERED_LIMIT,
    AnsweredKey,
    AnsweredPage,
    AnsweredTask,
    encode_cursor,
    next_key,
    start_key,
)
from apps.tasks.domain.exceptions import WaitingAgentNotFound
from apps.tasks.gateways import approval_gateway
from apps.tasks.usecases._waiting import approval_details, recipients
from core.user_action import user_action


def check_agent(workspace_id: int, agent_id: int | None) -> None:
    """Raises WaitingAgentNotFound unless `agent_id` is None or an agent of
    the workspace. Shared with list_waiting."""
    if (
        agent_id is not None
        and agent_gateway.find_agent_in_workspace(workspace_id, agent_id) is None
    ):
        raise WaitingAgentNotFound(agent_id)


@user_action("list_waiting")
def execute(
    workspace_id: int,
    *,
    board_id: int | None = None,
    agent_id: int | None = None,
    since: str | None = None,
    cursor: str | None = None,
    limit: int = DEFAULT_ANSWERED_LIMIT,
    within: "Collection[int] | None",
) -> AnsweredPage:
    """The answered approval requests (approved or replied, never open or
    superseded) of the workspace, by (answered_at, id), at most `limit`
    (K67): an agent reads the answers to what it asked and keeps the
    returned cursor. Optionally only one board's, or only those `agent_id`
    asked, or only the boards `within` (K395.2: the boards an MCP
    credential reaches; no default, K395.4: a caller always says which
    boards it may show, None only for every board of the workspace).
    Starts after `cursor`, or at answers given at `since` or later, or at
    the beginning. Read-only, so it takes no actor.

    The cursor moves only past the leading answers older than the settling
    window (domain/answered.py): younger ones come again on the next call.

    Raises BoardNotFound, WaitingAgentNotFound (also for another
    workspace's) or InvalidWaitingQuery. Only MCP reads it
    (`list_waiting` with `state: "answered"`).
    """
    start = start_key(since, cursor)
    if board_id is not None:
        board_gateway.get_board(workspace_id, board_id)
    check_agent(workspace_id, agent_id)
    # One more than asked: whether it exists is `has_more`.
    rows = approval_gateway.answered_in_workspace(
        workspace_id, board_id, agent_id, start, limit + 1, within=within
    )
    to = recipients(workspace_id, rows[:limit])
    tasks = tuple(
        AnsweredTask(
            board_id=row.task.column.board_id,
            board_name=row.task.column.board.name,
            task_id=row.task_id,
            task_key=row.task.key,
            task_title=row.task.title,
            request=approval_details(row, to=to.get(row.pk)),
        )
        for row in rows[:limit]
    )
    # Every listed request is answered, so answered_at is set.
    keys = [AnsweredKey(t.request.answered_at, t.request.id) for t in tasks]  # type: ignore[arg-type] # answered, so never None
    return AnsweredPage(
        tasks=tasks,
        cursor=encode_cursor(next_key(start, keys, now())),
        has_more=len(rows) > limit,
    )

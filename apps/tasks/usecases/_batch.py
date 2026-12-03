"""What archive_tasks and move_tasks share (K177): the replay, the checks
that refuse a whole batch before any effect, and the answer."""

from typing import TYPE_CHECKING

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.boards.gateways import column_gateway
from apps.tasks.domain.batches import (
    BatchResult,
    TaskIdBatch,
    batch_result_from_json,
    batch_result_json,
    single_board,
)
from apps.tasks.gateways import task_gateway

if TYPE_CHECKING:
    from apps.tasks.models import Task

BatchAnswer = tuple[list["Task"], BatchResult]


def replayed(event: AgentEvent, action: str) -> BatchAnswer | None:
    """Claim the event for `action` (the tool's name), the batch's first
    write. None when it is new; on a replay, the stored result with the
    tasks read again, as they are now."""
    if event_gateway.claim(event, action):
        return None
    return answer(batch_result_from_json(event_gateway.get_result(event)))


def lock_board(workspace_id: int, batch: TaskIdBatch, actor: Actor) -> None:
    """Refuse the batch unless every task is on one board of the workspace
    that `actor` may write on, naming every bad id at once; then lock that
    board's columns, in the order the single use cases lock them, so no
    other move or archive slips in between these checks and the effect."""
    board_id = single_board(batch, task_gateway.find_board_ids(workspace_id, batch.ids))
    check_acting_board.execute(actor, board_id)
    column_gateway.lock_board_columns(board_id)


def finish(event: AgentEvent, result: BatchResult) -> BatchAnswer:
    event_gateway.save_result(event, batch_result_json(result))
    return answer(result)


def answer(result: BatchResult) -> BatchAnswer:
    return task_gateway.get_tasks(result.task_ids), result

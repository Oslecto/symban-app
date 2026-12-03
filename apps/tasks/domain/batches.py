"""Batches of tasks (K177): archive_tasks and move_tasks act on a list of
task ids at once, all or nothing."""

from dataclasses import dataclass
from typing import Any

from apps.tasks.domain.exceptions import InvalidTaskBatch, TasksNotFound, TasksOnSeveralBoards

# Every task of a batch runs in one transaction that holds the lock on the
# board's columns, and people's drag and drop waits for it: 50 covers the
# real case (clearing a Done column) with room to spare (approval 157).
MAX_TASK_BATCH = 50


@dataclass(frozen=True)
class TaskIdBatch:
    """1 to MAX_TASK_BATCH distinct task ids, in the order given: the order
    the batch acts in and answers in."""

    ids: tuple[int, ...]

    def __post_init__(self) -> None:
        if not 1 <= len(self.ids) <= MAX_TASK_BATCH or len(set(self.ids)) != len(self.ids):
            raise InvalidTaskBatch(MAX_TASK_BATCH)


@dataclass(frozen=True)
class BatchResult:
    """What a batch did, stored with its event_id so a replay answers the
    same: the tasks in order, the comment it posted on each (task id,
    activity id) and the subtasks an archive took along."""

    task_ids: tuple[int, ...]
    comment_ids: tuple[tuple[int, int], ...]
    cascaded_task_ids: tuple[int, ...]

    def comment_id(self, task_id: int) -> int | None:
        return dict(self.comment_ids).get(task_id)


def single_board(batch: TaskIdBatch, board_ids: dict[int, int]) -> int:
    """The one board of the batch's tasks, given the board of each task
    found in the workspace. Raises TasksNotFound naming every id missing,
    or TasksOnSeveralBoards."""
    missing = tuple(task_id for task_id in batch.ids if task_id not in board_ids)
    if missing:
        raise TasksNotFound(missing)
    by_board: dict[int, tuple[int, ...]] = {}
    for task_id in batch.ids:
        board_id = board_ids[task_id]
        by_board[board_id] = (*by_board.get(board_id, ()), task_id)
    if len(by_board) > 1:
        raise TasksOnSeveralBoards(by_board)
    return next(iter(by_board))


# Any: the stored result is plain JSON (ProcessedEvent.result).
def batch_result_json(result: BatchResult) -> dict[str, Any]:
    return {
        "task_ids": list(result.task_ids),
        "comment_ids": [list(pair) for pair in result.comment_ids],
        "cascaded_task_ids": list(result.cascaded_task_ids),
    }


def batch_result_from_json(data: dict[str, Any]) -> BatchResult:
    return BatchResult(
        task_ids=tuple(data["task_ids"]),
        comment_ids=tuple((task_id, comment_id) for task_id, comment_id in data["comment_ids"]),
        cascaded_task_ids=tuple(data["cascaded_task_ids"]),
    )

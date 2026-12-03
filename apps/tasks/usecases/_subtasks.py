"""Shared by the use cases that link subtasks or read them (K54)."""

from collections import defaultdict
from collections.abc import Collection
from typing import TYPE_CHECKING

from apps.boards.gateways import column_gateway
from apps.tasks.domain.subtasks import LinkEnd, ParentRef, Subtask
from apps.tasks.gateways import approval_gateway, task_gateway

if TYPE_CHECKING:
    from apps.boards.models import Column
    from apps.tasks.models import Task


def link_end(task: "Task") -> LinkEnd:
    """What the link rules check of a task; its column must be loaded."""
    return LinkEnd(
        id=task.pk,
        board_id=task.column.board_id,
        parent_id=task.parent_id,
        has_subtasks=task_gateway.has_subtasks(task.pk),
        archived=task.archived_at is not None,
    )


def last_column(board_id: int) -> "Column":
    """The board's rightmost column: a subtask there is done. A board
    always has columns (removing the last one is refused)."""
    return column_gateway.list_columns(board_id)[-1]


def last_column_id(board_id: int) -> int:
    return last_column(board_id).pk


def subtask(task: "Task", done_column_id: int, waiting_ids: Collection[int]) -> Subtask:
    """A subtask as its parent lists it; its column must be loaded."""
    return Subtask(
        id=task.pk,
        key=task.key,
        title=task.title,
        column_id=task.column_id,
        column_name=task.column.name,
        archived=task.archived_at is not None,
        waiting=task.pk in waiting_ids,
        done=task.column_id == done_column_id,
        column_position=task.column.position,
    )


def board_subtasks(
    board_id: int, waiting_ids: Collection[int], done_column_id: int
) -> dict[int, list[Subtask]]:
    """Every subtask of the board, archived ones too, by parent id."""
    by_parent: dict[int, list[Subtask]] = defaultdict(list)
    for task in task_gateway.list_board_subtasks(board_id):
        assert task.parent_id is not None  # The gateway reads subtasks only.
        by_parent[task.parent_id].append(subtask(task, done_column_id, waiting_ids))
    return by_parent


def parent_ref(task: "Task") -> ParentRef | None:
    """The task's parent; `parent__column` must be loaded."""
    parent = task.parent
    if parent is None:
        return None
    return ParentRef(
        id=parent.pk,
        key=parent.key,
        title=parent.title,
        column_id=parent.column_id,
        column_name=parent.column.name,
    )


def task_subtasks(task: "Task") -> tuple[Subtask, ...]:
    """The task's subtasks, archived ones too, in creation order; its
    column must be loaded."""
    rows = task_gateway.list_subtasks(task.pk)
    if not rows:
        return ()
    done_column_id = last_column_id(task.column.board_id)
    waiting_ids = approval_gateway.waiting_task_ids(row.pk for row in rows)
    return tuple(subtask(row, done_column_id, waiting_ids) for row in rows)

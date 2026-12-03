"""Shared by the dispatch use cases: the task and board as a payload
carries them, read once when the dispatch is created."""

from typing import TYPE_CHECKING

from apps.boards.domain.links import board_path, card_path
from apps.dispatches.domain.payloads import BoardRef, TaskSnapshot
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.gateways import task_gateway
from core.canonical import public_url

if TYPE_CHECKING:
    from apps.boards.models import Board


def task_and_board(task_id: int) -> tuple[TaskSnapshot, BoardRef]:
    """Raises TaskNotFound."""
    task = task_gateway.find_with_board(task_id)
    if task is None:
        raise TaskNotFound()
    board = task.column.board
    snapshot = TaskSnapshot(
        id=task.pk,
        title=task.title,
        description=task.description,
        column_id=task.column_id,
        column_name=task.column.name,
        position=task.position,
        url=public_url(card_path(board.pk, board.name, task.pk, task.key, task.title)),
    )
    return snapshot, board_ref(board.pk, board.name)


def board_ref(board_id: int, name: str) -> BoardRef:
    return BoardRef(id=board_id, name=name, url=public_url(board_path(board_id, name)))


def workspace_id_of(task_id: int) -> int:
    """Raises TaskNotFound."""
    return _board_of(task_id).workspace_id


def board_is_archived(task_id: int) -> bool:
    """Whether the task's board is archived (K157.3). Raises TaskNotFound."""
    return _board_of(task_id).archived_at is not None


def _board_of(task_id: int) -> "Board":
    task = task_gateway.find_with_board(task_id)
    if task is None:
        raise TaskNotFound()
    return task.column.board

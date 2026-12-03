"""Shared by the use cases that set dependencies or read them (K212)."""

from collections import defaultdict
from typing import TYPE_CHECKING

from apps.tasks.domain.dependencies import Dependency, DependencyEnd
from apps.tasks.gateways import dependency_gateway
from apps.tasks.usecases._subtasks import last_column_id

if TYPE_CHECKING:
    from apps.tasks.models import Task


def dependency_end(task: "Task") -> DependencyEnd:
    """What the dependency rules check of a task; its column must be loaded."""
    return DependencyEnd(
        id=task.pk,
        key=task.key,
        board_id=task.column.board_id,
        parent_id=task.parent_id,
        archived=task.archived_at is not None,
    )


def _dependency(row: "Task", done_column_id: int) -> Dependency:
    """One task depended on, done when in the board's last column; its
    column must be loaded."""
    return Dependency(
        id=row.pk,
        key=row.key,
        title=row.title,
        column_id=row.column_id,
        column_name=row.column.name,
        done=row.column_id == done_column_id,
    )


def _hidden(row: "Task", done_column_id: int) -> bool:
    """A dependency archived from the last column is over (K277): the card,
    the detail and get_task stop showing it, instead of "K230 done" for
    good. One archived elsewhere still shows, and blocks (K212)."""
    return row.archived_at is not None and row.column_id == done_column_id


def task_dependencies(task: "Task") -> tuple[Dependency, ...]:
    """What the task depends on, in the order added, each done when in the
    board's last column, the hidden ones left out; the task's column must
    be loaded."""
    rows = dependency_gateway.list_dependencies(task.pk)
    if not rows:
        return ()
    done_column_id = last_column_id(task.column.board_id)
    return tuple(
        _dependency(row, done_column_id) for row in rows if not _hidden(row, done_column_id)
    )


def hidden_ids(board_id: int, rows: "list[Task]") -> set[int]:
    """The ids of the hidden ones among the tasks depended on."""
    if not rows:
        return set()
    done_column_id = last_column_id(board_id)
    return {row.pk for row in rows if _hidden(row, done_column_id)}


def board_dependencies(board_id: int, done_column_id: int) -> dict[int, tuple[Dependency, ...]]:
    """What each task of the board depends on, archived tasks too, by task
    id, in one query (K212.3); the hidden dependencies are left out, and a
    task without any dependency shown too."""
    dependencies: dict[int, list[Dependency]] = defaultdict(list)
    for link in dependency_gateway.list_for_board(board_id):
        if not _hidden(link.depends_on, done_column_id):
            dependencies[link.task_id].append(_dependency(link.depends_on, done_column_id))
    return {task_id: tuple(rows) for task_id, rows in dependencies.items()}


def task_blocks(task_id: int) -> tuple[str, ...]:
    """The keys of the tasks on the board that depend on it."""
    return tuple(row.key for row in dependency_gateway.list_dependents(task_id))

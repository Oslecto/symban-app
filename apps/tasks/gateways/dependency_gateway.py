"""Dependencies between tasks (K212): the TaskDependency rows."""

from collections import defaultdict
from collections.abc import Iterable

from django.db import connection

from apps.tasks.models import Task, TaskDependency


def lock_board(board_id: int) -> None:
    """Hold the board's dependencies until the transaction ends, so two
    changes on the board that together would close a cycle (A → B and,
    through other tasks, B → A) queue up and the second sees the first:
    row locks on the tasks named would miss the tasks in between. Advisory,
    as core/login_email_lock.py: nothing else waits on it. Take it before
    any row lock."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))", [f"task_dependencies:{board_id}"]
        )


def list_ids(task_id: int) -> list[int]:
    """The ids the task depends on, in the order they were added."""
    links = TaskDependency.objects.filter(task_id=task_id).order_by("pk")
    return list(links.values_list("depends_on_id", flat=True))


def list_dependencies(task_id: int) -> list[Task]:
    """The tasks it depends on, archived ones too, in the order they were
    added, each with its column."""
    return list(
        Task.objects.select_related("column")
        .filter(dependent_links__task_id=task_id)
        .order_by("dependent_links__pk")
    )


def list_dependents(task_id: int) -> list[Task]:
    """The tasks on the board that depend on it, archived ones left out."""
    return list(
        Task.objects.filter(
            dependency_links__depends_on_id=task_id, archived_at__isnull=True
        ).order_by("pk")
    )


def board_edges(board_id: int) -> dict[int, set[int]]:
    """Every dependency of the board: task id → the ids it depends on."""
    edges: dict[int, set[int]] = defaultdict(set)
    links = TaskDependency.objects.filter(task__board_id=board_id)
    for task_id, depends_on_id in links.values_list("task_id", "depends_on_id"):
        edges[task_id].add(depends_on_id)
    return dict(edges)


def add(task_id: int, depends_on_ids: Iterable[int]) -> None:
    TaskDependency.objects.bulk_create(
        TaskDependency(task_id=task_id, depends_on_id=depends_on_id)
        for depends_on_id in depends_on_ids
    )


def remove(task_id: int, depends_on_ids: Iterable[int]) -> None:
    TaskDependency.objects.filter(task_id=task_id, depends_on_id__in=list(depends_on_ids)).delete()


def list_for_board(board_id: int) -> list[TaskDependency]:
    """Every dependency of the board's tasks, archived ones too, by task
    then in the order added, each with the task it depends on and that
    task's column, in one query (K212.3: the board, list_tasks, get_board
    and get_board_summary read them for every card at once)."""
    return list(
        TaskDependency.objects.filter(task__board_id=board_id)
        .select_related("depends_on__column")
        .order_by("task_id", "pk")
    )

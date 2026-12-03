from datetime import datetime
from typing import TYPE_CHECKING

from django.db.models import Count, F, OuterRef, Subquery

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import status_via_credential
from apps.agents.models import WorkspaceToken
from apps.boards.models import Column
from apps.tasks.models import Task, TaskAssignee
from core import request_credential

if TYPE_CHECKING:
    from django.db.models import QuerySet


def _actor_field(actor: Actor) -> dict[str, int]:
    return {"agent_id": actor.id} if actor.is_agent else {"person_id": actor.id}


def add_assignee(task_id: int, assignee: Actor) -> bool:
    """Assign; True only when this call created the assignment. Already
    assigned is a no-op that keeps the row, and with it the agent's status.
    get_or_create inserts in a savepoint and falls back to the existing row
    on the unique (task, person) / (task, agent) violation, so of two racing
    requests exactly one gets True.
    """
    if assignee.is_agent:
        _, created = TaskAssignee.objects.get_or_create(task_id=task_id, agent_id=assignee.id)
    else:
        _, created = TaskAssignee.objects.get_or_create(task_id=task_id, person_id=assignee.id)
    return created


def find_assignee(task_id: int, assignee: Actor) -> TaskAssignee | None:
    """The assignment, with the person or agent and the connection of the
    agent's status (K240, with its person) loaded, or None."""
    return (
        TaskAssignee.objects.filter(task_id=task_id, **_actor_field(assignee))
        .select_related("person", "agent", "agent_status_via__created_by")
        .first()
    )


def remove_assignee(task_id: int, assignee: Actor) -> None:
    """Unassign, dropping the agent's status with the row. No-op if absent."""
    TaskAssignee.objects.filter(task_id=task_id, **_actor_field(assignee)).delete()


def lock_agent_assignee(task_id: int, agent_id: int) -> TaskAssignee | None:
    """The agent's assignment with the agent loaded, row-locked until the
    transaction ends (the agent row is not locked), or None when the agent
    is not assigned to the task. Serializes status changes, so two of them
    never both see the old status."""
    return (
        TaskAssignee.objects.select_for_update(of=("self",))
        .select_related("agent")
        .filter(task_id=task_id, agent_id=agent_id)
        .first()
    )


def _status_via(task_id: int, actor: Actor | None) -> int | None:
    """The workspace credential of the MCP call being served (K240), read
    like the timeline's provenance (activity_gateway.record), when it is one
    of the task's own workspace: a credential of another workspace is never
    kept, so no board can name it."""
    token_id = status_via_credential(request_credential.current(), actor)
    if token_id is None:
        return None
    task_workspace = Task.objects.filter(pk=task_id).values("column__board__workspace_id")
    same_workspace = WorkspaceToken.objects.filter(pk=token_id, workspace_id=task_workspace[:1])
    return same_workspace.values_list("pk", flat=True).first()


def set_agent_status(
    task_id: int, agent_id: int, status: str, changed_at: datetime, actor: Actor | None
) -> None:
    """Write the agent's status on the task, when it changed and the
    connection it came through (K240), `actor` being who changed it (None:
    the system). A no-op when it is not assigned."""
    TaskAssignee.objects.filter(task_id=task_id, agent_id=agent_id).update(
        agent_status=status,
        agent_status_changed_at=changed_at,
        agent_status_via_id=_status_via(task_id, actor),
    )


# K219.4: the person's membership comes with them, for their photo; K240:
# the credential the agent's status came through, with its person.
_WHO = ("person__membership", "agent", "agent_status_via__created_by")


def list_for_board(board_id: int) -> list[TaskAssignee]:
    """Every assignee of the board's tasks, with the person (and their
    membership) or agent loaded (one query), in assignment order within each
    task."""
    return list(TaskAssignee.objects.filter(task__column__board_id=board_id).select_related(*_WHO))


def list_for_task(task_id: int) -> list[TaskAssignee]:
    """The task's assignees with the person (and their membership) or agent
    loaded (one query), in assignment order."""
    return list(TaskAssignee.objects.filter(task_id=task_id).select_related(*_WHO))


def agent_ids(task_id: int) -> list[int]:
    """Ids of the agents assigned to the task, in assignment order."""
    rows = TaskAssignee.objects.filter(task_id=task_id, agent__isnull=False)
    return [agent_id for agent_id in rows.values_list("agent_id", flat=True) if agent_id]


def agent_ids_by_task(task_ids: list[int]) -> dict[int, frozenset[int]]:
    """The ids of the agents assigned to each of the tasks, by task id; a
    task with no agent is left out. One query (K350)."""
    by_task: dict[int, set[int]] = {}
    rows = TaskAssignee.objects.filter(task_id__in=task_ids, agent__isnull=False)
    for task_id, agent_id in rows.values_list("task_id", "agent_id"):
        by_task.setdefault(task_id, set()).add(agent_id)
    return {task_id: frozenset(agent_ids) for task_id, agent_ids in by_task.items()}


def _open_assignments() -> "QuerySet[TaskAssignee]":
    """Agents' assignments to tasks still open (K109): not archived and not
    in their board's last column, where a task is done. Each task's own
    board decides, so a task of another board assigned before K57.3 counts
    too."""
    last_column = Column.objects.filter(board_id=OuterRef("task__column__board_id")).order_by(
        "-position"
    )
    return (
        TaskAssignee.objects.filter(agent__isnull=False, task__archived_at__isnull=True)
        .annotate(last_column_id=Subquery(last_column.values("pk")[:1]))
        .exclude(task__column_id=F("last_column_id"))
    )


def open_task_counts(agent_ids: list[int]) -> dict[int, int]:
    """How many open tasks each agent is on, by agent id; an agent on none
    is left out. One query (K109.3: the Archive confirmation)."""
    rows = (
        _open_assignments()
        .filter(agent_id__in=agent_ids)
        .values("agent_id")
        .annotate(count=Count("pk"))
        .values_list("agent_id", "count")
    )
    return dict(rows)


def open_assignments_of_agent(agent_id: int) -> list[TaskAssignee]:
    """The agent's assignments to open tasks (_open_assignments), by task
    id, the agent loaded, row-locked until the transaction ends."""
    return list(
        _open_assignments()
        .filter(agent_id=agent_id)
        .select_related("agent")
        .select_for_update(of=("self",))
        .order_by("task_id")
    )

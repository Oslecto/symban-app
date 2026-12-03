from collections.abc import Iterable
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import publish_task_event
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.dependencies import (
    Dependency,
    check_dependency,
    dependency_change,
    dependency_ids,
)
from apps.tasks.domain.exceptions import DependencyNotFound, TaskNotFound
from apps.tasks.gateways import activity_gateway, dependency_gateway, task_gateway
from apps.tasks.usecases._dependencies import (
    dependency_end,
    hidden_ids,
    task_dependencies,
)
from apps.tasks.usecases._live import task_changed
from apps.tasks.usecases._timeline import activity_entry
from core.user_action import user_action

if TYPE_CHECKING:
    from collections.abc import Sequence

    from apps.tasks.models import Task


@user_action("set_task_dependencies")
def execute(
    workspace_id: int,
    task_id: int,
    depends_on: Iterable[int],
    *,
    actor: Actor,
    event: AgentEvent | None = None,
) -> tuple[Dependency, ...]:
    """Set the whole list of tasks `task_id` depends on (K212), as `actor`:
    the list replaces the current one, [] clears it. Each dependency added
    or removed is one "edited" entry on the task. Answers with the list as
    it now is.

    Only the dependencies added are checked (check_dependency): one kept
    was checked when it was added, as a parent link is (K54). A
    dependency archived from the last column is out of sight (K277): the
    list neither names nor drops it, and it comes back with the task.

    Concurrency: the board's dependencies are locked first
    (dependency_gateway.lock_board), so two changes that together would
    close a cycle queue up; then the task and the new dependencies are
    row-locked in id order.

    Idempotency (CLAUDE.md): the list is the final state, so the same list
    again writes nothing. The MCP tool also keys each call by (agent,
    event_id), claimed before the change in the same transaction: a replay
    answers with the list as it is. A refused call rolls the claim back, so
    the agent can retry with the same id. The UI passes no event.

    Shared by the MCP `set_task_dependencies` tool and the task detail's
    "Depends on" block. Raises TaskNotFound (also for a task of another
    workspace), or the InvalidTaskDependency the list breaks.
    """
    wanted = dependency_ids(depends_on)
    with transaction.atomic():
        current = task_gateway.find_task(workspace_id, task_id)
        if current is None:
            raise TaskNotFound()
        board_id = current.column.board_id
        check_acting_board.execute(actor, board_id)
        dependency_gateway.lock_board(board_id)
        locked = task_gateway.lock_tasks(workspace_id, {task_id, *wanted})
        task = locked.get(task_id)
        if task is None:
            raise TaskNotFound()
        if event is not None and not event_gateway.claim(event, "set_task_dependencies"):
            return task_dependencies(task)
        before = {row.pk: row for row in dependency_gateway.list_dependencies(task_id)}
        hidden = hidden_ids(board_id, list(before.values()))
        change = dependency_change(list(before), wanted, hidden)
        if not change:
            return task_dependencies(task)
        added = _checked(task, locked, change.added)
        dependency_gateway.remove(task_id, change.removed)
        dependency_gateway.add(task_id, change.added)
        for row in [before[i] for i in change.removed]:
            _record(task_id, row, actor, added=False)
        for row in added:
            _record(task_id, row, actor, added=True)
        task_changed(task_id)
        return task_dependencies(task)


def _checked(task: "Task", locked: dict[int, "Task"], ids: "Sequence[int]") -> list["Task"]:
    """The tasks to add, each checked against the board's dependencies.
    Raises DependencyNotFound for one outside the workspace."""
    edges = dependency_gateway.board_edges(task.column.board_id) if ids else {}
    rows = []
    for dependency_id in ids:
        dependency = locked.get(dependency_id)
        if dependency is None:
            raise DependencyNotFound()
        check_dependency(dependency_end(task), dependency_end(dependency), edges)
        rows.append(dependency)
    return rows


def _record(task_id: int, dependency: "Task", actor: Actor, *, added: bool) -> None:
    payload = {
        "fields": ["depends_on"],
        "dependency": {"id": dependency.pk, "key": dependency.key, "name": dependency.title},
        "added": added,
    }
    edited = activity_gateway.record(task_id, ActivityKind.EDITED, actor, payload=payload)
    publish_task_event.execute(
        actor, DispatchEvent.TASK_EDITED, task_id, activity=activity_entry(edited)
    )

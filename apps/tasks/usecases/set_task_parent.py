from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import publish_task_event
from apps.tasks.domain.activity import ActivityKind, Payload, named
from apps.tasks.domain.exceptions import ParentNotFound, TaskNotFound
from apps.tasks.domain.subtasks import check_parent
from apps.tasks.gateways import activity_gateway, task_gateway
from apps.tasks.usecases._live import task_changed
from apps.tasks.usecases._subtasks import link_end
from apps.tasks.usecases._timeline import activity_entry
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.tasks.models import Task


def _named(task: "Task | None") -> Payload | None:
    return None if task is None else named(task.pk, task.title)


@user_action("set_task_parent")
def execute(
    workspace_id: int,
    task_id: int,
    parent_id: int | None,
    *,
    actor: Actor,
    event: AgentEvent | None = None,
) -> "Task":
    """Make a task a subtask of `parent_id`, move it to another parent, or,
    with None, take it out of its parent, as `actor` (K54). The "edited"
    entry goes on the subtask, naming the new parent and the previous one.

    Concurrency: the task and the new parent are row-locked (in id order)
    before the one-level rule is checked, so two links that would chain
    three levels queue up and the second one sees the first.

    Idempotency (CLAUDE.md): the call names the final state, so a task
    already so writes nothing and is checked against no rule. The MCP tool also keys each call by (agent,
    event_id), claimed before the change in the same transaction: a replay
    answers with the task as it is. A refused call rolls the claim back,
    so the agent can retry with the same id. The UI passes no event.

    Shared by the MCP `set_task_parent` tool and, from K54.4, the task
    modal's Parent picker. Raises TaskNotFound (also for a task of another
    workspace), ParentNotFound, or the InvalidTaskParent the link breaks.
    """
    with transaction.atomic():
        current = task_gateway.find_task(workspace_id, task_id)
        if current is None:
            raise TaskNotFound()
        check_acting_board.execute(actor, current.column.board_id)
        if current.parent_id == parent_id:
            # Already so: success with no effect, before any lock or rule (a
            # parent archived since must not refuse its own subtask), so it
            # never queues behind an archive of that parent either.
            if event is not None:
                event_gateway.claim(event, "set_task_parent")
            return current
        ids = {task_id} if parent_id is None else {task_id, parent_id}
        locked = task_gateway.lock_tasks(workspace_id, ids)
        task = locked.get(task_id)
        if task is None:
            raise TaskNotFound()
        if event is not None and not event_gateway.claim(event, "set_task_parent"):
            return task
        parent = None
        if parent_id is not None:
            parent = locked.get(parent_id)
            if parent is None:
                raise ParentNotFound()
            check_parent(link_end(task), link_end(parent))
        if task.parent_id != parent_id:
            previous = None if task.parent_id is None else task_gateway.get_task(task.parent_id)
            task_gateway.set_parent(task_id, parent_id)
            payload = {
                "fields": ["parent"],
                "parent": _named(parent),
                "previous_parent": _named(previous),
            }
            edited = activity_gateway.record(task_id, ActivityKind.EDITED, actor, payload=payload)
            publish_task_event.execute(
                actor, DispatchEvent.TASK_EDITED, task_id, activity=activity_entry(edited)
            )
            task_changed(task_id)
        return task_gateway.get_task(task_id)

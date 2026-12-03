from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import publish_task_event
from apps.tasks.domain.activity import ActivityKind, Payload
from apps.tasks.domain.checklists import ChecklistItemChange, set_checklist_item
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.gateways import activity_gateway, task_gateway
from apps.tasks.usecases._live import task_changed
from apps.tasks.usecases._timeline import activity_entry
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.tasks.models import Task


def _edited(change: ChecklistItemChange) -> Payload:
    item = {"index": change.item, "text": change.item_text, "checked": change.checked}
    return {"fields": ["description"], "checklist_item": item}


@user_action("set_checklist_item")
def execute(
    workspace_id: int,
    task_id: int,
    change: ChecklistItemChange,
    *,
    actor: Actor,
    event: AgentEvent | None = None,
) -> "Task":
    """Check or uncheck one checklist item of a task's description, as
    `actor` (K34): only that item's `[ ]`/`[x]` is rewritten.

    Concurrency: the change names the item's index and text as the caller
    read them, checked against the row-locked description, so a stale call
    raises ChecklistItemChanged instead of undoing someone else's edit.

    Idempotency (CLAUDE.md): the change names the final state, so an item
    already so writes nothing (no task write, no "edited" entry, no
    `task.edited` event). The MCP tool also keys each call by (agent,
    event_id), claimed before the change in the same transaction: a replay
    answers with the task as it is and does not set the item again, even if
    someone changed it since. A call that fails rolls the claim back, so the
    agent can retry with the same id. The UI passes no event.

    Shared by the task modal's checkboxes and the MCP `set_checklist_item`
    tool.

    Raises TaskNotFound (also for a task of another workspace) or
    ChecklistItemChanged.
    """
    with transaction.atomic():
        task = task_gateway.lock_task(workspace_id, task_id)
        if task is None:
            raise TaskNotFound()
        if event is not None and not event_gateway.claim(event, "set_checklist_item"):
            return task
        check_acting_board.execute(actor, task.column.board_id)
        description = set_checklist_item(task.description, change)
        if description != task.description:
            task_gateway.update_fields(task_id, {"description": description})
            edited = activity_gateway.record(
                task_id, ActivityKind.EDITED, actor, payload=_edited(change)
            )
            publish_task_event.execute(
                actor, DispatchEvent.TASK_EDITED, task_id, activity=activity_entry(edited)
            )
            task_changed(task_id)
        return task_gateway.get_task(task_id)

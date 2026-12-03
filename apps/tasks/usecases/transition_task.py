from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent
from apps.agents.gateways import event_gateway
from apps.boards.domain.column_names import ColumnName
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.domain.timeline import ActivityEntry
from apps.tasks.gateways import activity_gateway, assignee_gateway, task_gateway
from apps.tasks.usecases import add_comment, assign_task, move_task, set_agent_status
from apps.tasks.usecases._timeline import activity_entry
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.tasks.models import Task


@dataclass(frozen=True)
class Transition:
    """The task where it ended (its column loaded) and the comment that
    explains the transition."""

    task: "Task"
    comment: ActivityEntry


# Agent-only (docs/mcp-parity.md, "Agent-only tools"): a shortcut over
# capabilities a person already has in the UI. No view calls it; the mark
# names the tool so the parity gate checks it is registered.
@user_action("transition_task")
def execute(
    workspace_id: int,
    task_id: int,
    column: int | ColumnName,
    comment: str,
    *,
    actor: Actor,
    event: AgentEvent,
    position: int | None = None,
    assign_agent_id: int | None = None,
    status: AgentStatus | None = None,
    replace: bool = True,
) -> Transition:
    """Pass a card on in one call (K174): comment, move it to `column` (at
    `position`, or the bottom), assign `assign_agent_id` and set the
    actor's own status, in that order, through the same use cases the
    separate calls use. So the timeline, the webhooks and the live updates
    are theirs. The comment goes first so whoever the move or the
    assignment wakes finds it; assigning before the status lets an agent
    assign itself and set its status in one call. The same column records
    no move.

    With `replace` (the default, K220) `assign_agent_id` replaces the
    task's other agents, the caller included; people stay. A caller handing
    the task over that way has no status left there, so `status` is skipped.

    All or nothing: any error rolls every step back, the event record
    included. The comment cannot be derived from state, so the call is
    keyed by (agent, event_id), claimed before any effect (CLAUDE.md,
    "Idempotency"): a replay answers with the first comment and the task
    as it is now, and changes nothing.

    Raises what the composed use cases raise: InvalidComment, TaskNotFound,
    TaskArchived, ColumnNotFound, ColumnNameNotFound, ColumnNameAmbiguous,
    InvalidTaskPosition, AssigneeNotInWorkspace, AgentArchived,
    AssigneeOnAnotherBoard, AgentNotAssigned or ActingAgentOnAnotherBoard.
    """
    with transaction.atomic():
        if not event_gateway.claim(event, "transition_task"):
            first = activity_gateway.get(event_gateway.get_result(event)["activity_id"])
            return Transition(_task(workspace_id, task_id), activity_entry(first))
        entry = add_comment.execute(workspace_id, task_id, comment, actor=actor)
        move_task.execute(workspace_id, task_id, column, position, actor=actor)
        handed_over = _hands_over(task_id, actor, assign_agent_id, replace)
        if assign_agent_id is not None:
            assign_task.execute(
                workspace_id, task_id, Actor.agent(assign_agent_id), actor=actor, replace=replace
            )
        if status is not None and not handed_over:
            set_agent_status.execute(actor, task_id, status)
        event_gateway.save_result(event, {"activity_id": entry.id})
        return Transition(_task(workspace_id, task_id), entry)


def _hands_over(task_id: int, actor: Actor, assign_agent_id: int | None, replace: bool) -> bool:
    """Whether the replace takes the caller, assigned now, off the task
    (K220). Its status goes with it, so the `status` argument has nowhere to
    land and is skipped: failing would undo the usual "move, assign the next
    agent, stopped". A caller not on the task still gets AgentNotAssigned."""
    if not replace or assign_agent_id is None or actor == Actor.agent(assign_agent_id):
        return False
    return assignee_gateway.find_assignee(task_id, actor) is not None


def _task(workspace_id: int, task_id: int) -> "Task":
    """The task with its column loaded. A replay naming a task outside the
    workspace is not found, as the first call would have been."""
    task = task_gateway.find_task(workspace_id, task_id)
    if task is None:
        raise TaskNotFound()
    return task

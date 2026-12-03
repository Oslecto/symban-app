from dataclasses import dataclass
from typing import TYPE_CHECKING

from apps.agents.domain.actors import Actor
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import publish_task_event
from apps.tasks.domain.activity import ActivityKind, named
from apps.tasks.gateways import activity_gateway, approval_gateway, assignee_gateway
from apps.tasks.usecases._assignees import assignee_payload
from apps.tasks.usecases._live import task_changed
from apps.tasks.usecases._timeline import activity_entry

if TYPE_CHECKING:
    from apps.tasks.models import ApprovalRequest, TaskAssignee


@dataclass(frozen=True)
class Released:
    """What archiving an agent took from its tasks (K109): the open tasks
    it was unassigned from and the open requests it asked that were
    withdrawn, each by id."""

    unassigned_task_ids: tuple[int, ...]
    withdrawn_request_ids: tuple[int, ...]


def execute(agent_id: int, *, actor: Actor) -> Released:
    """Unassign the agent from its open tasks (not archived, not in their
    board's last column) and withdraw the open approval requests it asked,
    each with a timeline entry on its task naming `actor`, who archived it
    (K109, decisions 2 and 4). Done tasks keep it as a record.

    Not a user action of its own: archive_agent calls it inside its
    transaction, once the agent is archived, so a replay of the archive
    releases nothing. Each unassignment publishes `task.unassigned` as
    unassign_task does; a withdrawal publishes nothing (the agent's
    `agent.archived` event counts them).
    """
    unassigned = [
        _unassign(row, actor) for row in assignee_gateway.open_assignments_of_agent(agent_id)
    ]
    withdrawn = approval_gateway.withdraw_open_of_agent(agent_id)
    for request in withdrawn:
        _record_withdrawal(request, actor)
    changed_tasks = [*unassigned, *(request.task_id for request in withdrawn)]
    if changed_tasks:
        # One signal: every task is in the agent's workspace, and open
        # boards reload once per change (K38.5).
        task_changed(changed_tasks[0])
    return Released(
        unassigned_task_ids=tuple(unassigned),
        withdrawn_request_ids=tuple(request.pk for request in withdrawn),
    )


def _unassign(row: "TaskAssignee", actor: Actor) -> int:
    assert row.agent is not None  # An agent's assignment, by the query.
    assignee_gateway.remove_assignee(row.task_id, Actor.agent(row.agent.pk))
    entry = activity_gateway.record(
        row.task_id, ActivityKind.UNASSIGNED, actor, payload=assignee_payload(row)
    )
    publish_task_event.execute(
        actor, DispatchEvent.TASK_UNASSIGNED, row.task_id, activity=activity_entry(entry)
    )
    return row.task_id


def _record_withdrawal(request: "ApprovalRequest", actor: Actor) -> None:
    activity_gateway.record(
        request.task_id,
        ActivityKind.APPROVAL_WITHDRAWN,
        actor,
        payload={
            "request_id": request.pk,
            "question": request.question,
            "agent": named(request.agent.pk, request.agent.name),
        },
    )

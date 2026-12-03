"""Shared by set_agent_status and deliver_dispatch: an agent's status on a task
changes, and the timeline says so (#9)."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from apps.agents.domain.actors import Actor
from apps.tasks.domain.activity import ActivityKind, named
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.gateways import activity_gateway, assignee_gateway
from apps.tasks.usecases._live import task_changed

if TYPE_CHECKING:
    from apps.tasks.models import Activity


@dataclass(frozen=True)
class StatusChange:
    """`assigned` is False when the agent is not assigned to the task;
    `recorded` is the new "status_changed" entry, None when the status was
    already the one asked for (or the agent is not assigned)."""

    assigned: bool
    recorded: "Activity | None" = None


def change_agent_status(
    task_id: int, agent_id: int, status: AgentStatus, *, actor: Actor | None, text: str = ""
) -> StatusChange:
    """Set the agent's status on the task and record "status_changed" by
    `actor` (None: the system), with `text` as its message. Call inside the
    caller's transaction. Mirror state: the same status again writes
    nothing, so a replay adds no entry. A change tells the open boards
    (K38), for an agent's call and for the system's alike."""
    row = assignee_gateway.lock_agent_assignee(task_id, agent_id)
    if row is None:
        return StatusChange(assigned=False)
    if row.agent_status == status.value:
        return StatusChange(assigned=True)
    assert row.agent is not None  # Filtered on agent_id.
    recorded = activity_gateway.record(
        task_id,
        ActivityKind.STATUS_CHANGED,
        actor,
        text=text,
        payload={
            "agent": named(agent_id, row.agent.name),
            "from": row.agent_status,
            "to": status.value,
        },
    )
    # Stamped with its entry's time, so `status_since` (K70) and the
    # timeline agree.
    assignee_gateway.set_agent_status(task_id, agent_id, status.value, recorded.created_at, actor)
    task_changed(task_id)
    return StatusChange(assigned=True, recorded=recorded)

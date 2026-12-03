from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.usecases import check_acting_board
from apps.analytics.domain.card_writes import CardAction
from apps.analytics.usecases import record_card_written
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import publish_task_event
from apps.tasks.domain.activity import normalize_status_message
from apps.tasks.domain.exceptions import AgentNotAssigned, OnlyAgentsHaveStatus
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.gateways import task_gateway
from apps.tasks.usecases._agent_status import change_agent_status
from apps.tasks.usecases._timeline import activity_entry


def execute(actor: Actor, task_id: int, status: AgentStatus, message: str = "") -> None:
    """An agent sets its own status on a task it is assigned to.

    There is no agent argument: the actor is the agent whose status changes
    (over MCP, the call's `as_agent`, K31.2), so one call cannot touch
    another agent's status. The
    adapter parses the raw value with parse_agent_status, which rejects
    "waiting". Mirror state: a replay finds the status already set and
    writes nothing, so the "status_changed" timeline entry (#9) is recorded
    once. `message` (optional) is that entry's text, so it is kept only
    when the status changes; progress notes are comments. A change is
    published as `agent.status_changed` to the workspace webhook (K31.5.2).
    A status the system sets after a failed delivery (deliver_dispatch) is
    delivery telemetry and is not published.

    Raises OnlyAgentsHaveStatus, InvalidComment (a message too long),
    AgentNotAssigned (also for an unknown task, so an agent cannot probe
    tasks outside its assignments) or ActingAgentOnAnotherBoard (an agent
    assigned to another board's task before K57.3, K57.4).
    """
    if not actor.is_agent:
        raise OnlyAgentsHaveStatus()
    text = normalize_status_message(message)
    with transaction.atomic():
        change = change_agent_status(task_id, actor.id, status, actor=actor, text=text)
        if not change.assigned:
            raise AgentNotAssigned()
        # Checked once assigned, so an unknown task still reads as "not
        # assigned"; a refusal rolls the change back with the transaction.
        task = task_gateway.find_with_board(task_id)
        assert task is not None  # The agent is assigned to it.
        check_acting_board.execute(actor, task.column.board_id)
        if change.recorded is not None:
            record_card_written.execute(
                task.column.board.workspace_id,
                task.column.board_id,
                task_id,
                CardAction.AGENT_STATUS,
                actor,
            )
            publish_task_event.execute(
                actor,
                DispatchEvent.AGENT_STATUS_CHANGED,
                task_id,
                activity=activity_entry(change.recorded),
            )

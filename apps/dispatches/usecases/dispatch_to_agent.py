import uuid

from django.db import transaction
from django.utils import timezone

from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.gateways import agent_gateway
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.domain.payloads import (
    AgentRef,
    BoardRef,
    McpHint,
    Payload,
    TaskSnapshot,
    build_payload,
)
from apps.dispatches.gateways import delivery_gateway, queue_gateway
from apps.dispatches.usecases._snapshots import task_and_board


def _task_and_board(task_id: int | None) -> tuple[TaskSnapshot | None, BoardRef | None]:
    if task_id is None:
        return None, None
    return task_and_board(task_id)


def execute(
    agent_id: int,
    event: DispatchEvent,
    task_id: int | None,
    hint: McpHint | None = None,
    activity: Payload | None = None,
) -> uuid.UUID:
    """Create a dispatch to the agent's webhook and queue its delivery.

    The payload is a snapshot taken now and stored, so every attempt sends
    the same bytes under the same dispatch_id. Call it inside the triggering
    use case's transaction: the job is enqueued on commit, so a rollback
    leaves neither a row nor a job. `hint` overrides the payload's default
    "call get_task next"; `activity` is the timeline entry that caused it.
    Returns the dispatch_id.

    Raises AgentNotFound or TaskNotFound.
    """
    with transaction.atomic():
        agent = agent_gateway.find_agent(agent_id)
        if agent is None:
            raise AgentNotFound()
        task, board = _task_and_board(task_id)
        dispatch_id = uuid.uuid4()
        payload = build_payload(
            event,
            str(dispatch_id),
            timezone.now().isoformat(),
            AgentRef(id=agent.pk, name=agent.name),
            task,
            board,
            hint,
            activity,
        )
        delivery_gateway.create(dispatch_id, agent.pk, task_id, event.value, payload)
        queue_gateway.enqueue_delivery(dispatch_id)
    return dispatch_id

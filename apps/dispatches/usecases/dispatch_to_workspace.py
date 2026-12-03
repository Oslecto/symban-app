import uuid
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils import timezone

from apps.agents.gateways import agent_gateway
from apps.boards.gateways import board_gateway
from apps.dispatches.domain.payloads import (
    AgentRef,
    AssigneeRef,
    BoardRef,
    TaskSnapshot,
    WorkspaceDispatch,
    WorkspaceEvent,
    WorkspaceRef,
    build_workspace_payload,
)
from apps.dispatches.gateways import delivery_gateway, queue_gateway, workspace_webhook_gateway
from apps.dispatches.usecases._snapshots import board_ref, task_and_board
from apps.tasks.gateways import assignee_gateway
from apps.tasks.usecases._assignees import card_assignee

if TYPE_CHECKING:
    from apps.tasks.models import TaskAssignee


def _assignee(row: "TaskAssignee") -> AssigneeRef:
    card = card_assignee(row)
    status = card.status.value if card.is_agent else None
    return AssigneeRef(kind=card.actor.kind.value, id=card.actor.id, name=card.name, status=status)


def _agents(agent_ids: tuple[int, ...]) -> tuple[AgentRef, ...]:
    agents = (agent_gateway.find_agent(agent_id) for agent_id in agent_ids)
    return tuple(AgentRef(id=a.pk, name=a.name) for a in agents if a is not None)


def _snapshot(
    workspace_id: int, published: WorkspaceEvent
) -> tuple[TaskSnapshot | None, BoardRef | None, tuple[AssigneeRef, ...]]:
    """The task, its board and its assignees as they are now; for a change
    with no task, only the board it is about (when it is about one)."""
    if published.task_id is not None:
        task, board = task_and_board(published.task_id)
        rows = assignee_gateway.list_for_task(published.task_id)
        return task, board, tuple(_assignee(row) for row in rows)
    if published.board_id is not None:
        found = board_gateway.get_board(workspace_id, published.board_id)
        return None, board_ref(found.pk, found.name), ()
    return None, None, ()


def execute(subscription_id: int, published: WorkspaceEvent) -> uuid.UUID | None:
    """Queue one delivery of `published` to the workspace webhook (K31.5),
    payload version 2, for its manager agent to route.

    Idempotent per business event: the row is unique per webhook and
    event_id, so a replay queues nothing and returns None. Call it inside
    the triggering use case's transaction: the job is enqueued on commit,
    and a rollback leaves neither the row nor the job. Returns the new
    dispatch_id.

    Raises TaskNotFound or BoardNotFound.
    """
    with transaction.atomic():
        subscription = workspace_webhook_gateway.get(subscription_id)
        task, board, assignees = _snapshot(subscription.workspace_id, published)
        manager = subscription.manager_agent
        dispatch_id = uuid.uuid4()
        payload = build_workspace_payload(
            WorkspaceDispatch(
                event=published.event,
                event_id=published.event_id,
                dispatch_id=str(dispatch_id),
                created_at=timezone.now().isoformat(),
                workspace=WorkspaceRef(
                    id=subscription.workspace_id, name=subscription.workspace.name
                ),
                recipient=AgentRef(id=manager.pk, name=manager.name),
                task=task,
                board=board,
                assignees=assignees,
                target_agents=_agents(published.target_agent_ids),
                activity=published.activity,
                hint=published.hint,
                change=published.change,
            )
        )
        if not delivery_gateway.create_for_subscription(
            dispatch_id,
            subscription.pk,
            manager.pk,
            published.task_id,
            published.event.value,
            published.event_id,
            payload,
        ):
            return None
        queue_gateway.enqueue_delivery(dispatch_id)
    return dispatch_id

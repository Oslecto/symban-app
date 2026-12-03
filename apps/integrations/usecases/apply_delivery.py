from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import AgentError
from apps.boards.domain.exceptions import BoardError
from apps.boards.gateways import column_gateway
from apps.integrations.domain.deliveries import (
    DeliveryStatus,
    Extracted,
    failure_reason,
    not_assigned_note,
)
from apps.integrations.domain.entities import GroupedDone
from apps.integrations.domain.exceptions import DeliveryNotFound, IntegrationError
from apps.integrations.domain.grouping import (
    DeliveryEffect,
    decide,
    decide_move,
    event_comment,
    moved_comment,
    occurrence_comment,
    reopened_comment,
)
from apps.integrations.domain.rules import Action
from apps.integrations.gateways import delivery_gateway, group_gateway, integration_gateway
from apps.integrations.usecases._grouped import closing_column_id, task_state
from apps.integrations.usecases._switched_on import off_reason
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import add_comment, assign_task, create_task, move_task

if TYPE_CHECKING:
    from apps.integrations.models import Integration
    from apps.tasks.models import Task

# The domain errors a task change can be refused with: the delivery fails
# with the error's own message. Anything else (database down) propagates.
_REFUSALS = (TaskError, BoardError, AgentError, IntegrationError)


@dataclass(frozen=True)
class _Applied:
    """What a delivery did; no effect means it was ignored, `note` why."""

    effect: DeliveryEffect | None
    task_id: int | None
    note: str = ""


def execute(delivery_id: int) -> None:
    """Apply an accepted delivery (the worker's job, K134.3): create its
    task, or, with "Group by", comment on or reopen the group's task, as the
    integration (ADR-002, item 6), through the same use cases as the UI and
    MCP, so the timeline and the webhooks see it like any other change.

    Idempotent (CLAUDE.md, "Idempotency"): the integration row is locked,
    then the delivery is taken with a compare-and-set received → applied in
    the same transaction as the effect; a second run finds it taken and does
    nothing. Deliveries of one integration apply one at a time, so two of a
    group never both create its task.

    An integration turned off meanwhile, or whose board was archived,
    applies nothing: the delivery fails with TURNED_OFF or BOARD_ARCHIVED. A task change the board refuses (an empty title, say) marks the
    delivery failed with that error's message and changes nothing; an
    assignee that cannot take the task leaves it unassigned, with a note.
    Either way the extracted fields are dropped (ADR-002, item 4).

    Raises DeliveryNotFound when the delivery is gone (swept).
    """
    delivery = delivery_gateway.find(delivery_id)
    if delivery is None:
        raise DeliveryNotFound()
    with transaction.atomic():
        integration = integration_gateway.lock_for_delivery(delivery.integration_id)
        if not delivery_gateway.claim(delivery_id):
            return
        off = off_reason(integration)
        if off is not None:
            # Turned off (or its board archived) between the 202 and the
            # worker: off means no new task (set_integration_enabled).
            delivery_gateway.finish(
                delivery_id,
                status=DeliveryStatus.FAILED,
                effect=None,
                task_id=None,
                reason=off,
            )
            return
        extracted = Extracted.from_json(delivery.extracted)
        try:
            with transaction.atomic():
                applied = _apply(integration, extracted, delivery.created_at)
        except _REFUSALS as refused:
            delivery_gateway.finish(
                delivery_id,
                status=DeliveryStatus.FAILED,
                effect=None,
                task_id=None,
                reason=failure_reason(refused),
            )
            return
        delivery_gateway.finish(
            delivery_id,
            status=DeliveryStatus.IGNORED if applied.effect is None else DeliveryStatus.APPLIED,
            effect=applied.effect,
            task_id=applied.task_id,
            reason=applied.note,
        )


def _apply(integration: "Integration", extracted: Extracted, at: datetime) -> _Applied:
    """The delivery's action (K134.4) on its group's task: create (or, with
    a live task, comment on or reopen it), comment, close, reopen or move
    (K326.4). An action the task's state makes moot is ignored, with the
    reason."""
    task = group_gateway.find_task(integration.pk, extracted.group) if extracted.group else None
    if extracted.action is Action.MOVE and extracted.move_to is not None:
        return _move(integration, extracted, task, extracted.move_to, at)
    decision = decide(
        extracted.action, task_state(integration, task), GroupedDone(integration.on_grouped_done)
    )
    if decision.effect is None:
        return _Applied(None, None if task is None else task.pk, decision.reason)
    actor = Actor.integration(integration.pk)
    if decision.effect is DeliveryEffect.CREATED or task is None:
        return _create(integration, extracted, actor)
    workspace_id = integration.board.workspace_id
    to_column = {
        DeliveryEffect.CLOSED: closing_column_id(integration),
        DeliveryEffect.REOPENED: integration.column_id,
    }.get(decision.effect)
    if to_column is not None:
        move_task.execute(workspace_id, task.pk, to_column, actor=actor)
    add_comment.execute(workspace_id, task.pk, _comment(extracted, decision.effect), actor=actor)
    return _Applied(decision.effect, task.pk)


def _move(
    integration: "Integration",
    extracted: Extracted,
    task: "Task | None",
    target: int,
    at: datetime,
) -> _Applied:
    """A move rule (K326.4): the group's task only goes forward, by the
    columns' current order; without one, it starts in the rule's column."""
    columns = [
        (column.pk, column.name) for column in column_gateway.list_columns(integration.board_id)
    ]
    decision = decide_move(
        found=task is not None,
        archived=task is not None and task.archived_at is not None,
        task_column=None if task is None else task.column_id,
        target=target,
        columns=columns,
    )
    if decision.effect is None:
        return _Applied(None, None if task is None else task.pk, decision.reason)
    actor = Actor.integration(integration.pk)
    if task is None:
        return _create(integration, extracted, actor, column_id=target)
    workspace_id = integration.board.workspace_id
    move_task.execute(workspace_id, task.pk, target, actor=actor)
    add_comment.execute(workspace_id, task.pk, moved_comment(extracted.event, at), actor=actor)
    return _Applied(DeliveryEffect.MOVED, task.pk)


def _comment(extracted: Extracted, effect: DeliveryEffect) -> str:
    """A create on the group's live task is a new occurrence; any other
    action names the provider's event (`Resolved: …`)."""
    if extracted.action is not Action.CREATE:
        return event_comment(extracted.event, extracted.title)
    if effect is DeliveryEffect.REOPENED:
        return reopened_comment(extracted.title)
    return occurrence_comment(extracted.title)


def _create(
    integration: "Integration", extracted: Extracted, actor: Actor, column_id: int | None = None
) -> _Applied:
    """A new task in the integration's column, or `column_id` (a move's)."""
    workspace_id = integration.board.workspace_id
    task = create_task.execute(
        workspace_id,
        integration.column_id if column_id is None else column_id,
        TaskData(extracted.title, extracted.description),
        actor=actor,
    )
    if extracted.group:
        group_gateway.point_group(integration.pk, extracted.group, task.pk)
    note = ""
    if integration.assignee_agent_id is not None:
        note = _assign(workspace_id, task.pk, integration.assignee_agent_id, actor)
    return _Applied(DeliveryEffect.CREATED, task.pk, note)


def _assign(workspace_id: int, task_id: int, agent_id: int, actor: Actor) -> str:
    """Assign the integration's agent (its webhook is told, as for any
    assignment). An agent that cannot take it (archived, moved to another
    board) leaves the task unassigned rather than losing the delivery."""
    try:
        with transaction.atomic():
            assign_task.execute(workspace_id, task_id, Actor.agent(agent_id), actor=actor)
    except (TaskError, AgentError) as refused:
        return not_assigned_note(refused)
    return ""

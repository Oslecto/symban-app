"""WebhookDelivery rows. Every status change is a compare-and-set on the
status the caller expects (CLAUDE.md, "Idempotency"), so a duplicated job
finds nothing to update instead of sending again."""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.dispatches.domain.payloads import Payload
from apps.dispatches.domain.statuses import DeliveryStatus
from apps.dispatches.models import WebhookDelivery

if TYPE_CHECKING:
    from django.db.models import QuerySet

PENDING, SENDING = DeliveryStatus.PENDING.value, DeliveryStatus.SENDING.value


def create(
    dispatch_id: UUID, agent_id: int, task_id: int | None, event: str, payload: Payload
) -> WebhookDelivery:
    return WebhookDelivery.objects.create(
        dispatch_id=dispatch_id, agent_id=agent_id, task_id=task_id, event=event, payload=payload
    )


def create_for_subscription(
    dispatch_id: UUID,
    subscription_id: int,
    manager_agent_id: int,
    task_id: int | None,
    event: str,
    event_id: str,
    payload: Payload,
) -> bool:
    """Queue `event_id` for the workspace webhook. False when it already is
    (a replay): the unique (subscription, event_id) constraint is the
    processed-event record, written with the triggering change. A concurrent
    replay blocks on the index until the first commits or rolls back.
    `task_id` is None for a change no task is part of (a board, an agent)."""
    try:
        with transaction.atomic():
            WebhookDelivery.objects.create(
                dispatch_id=dispatch_id,
                subscription_id=subscription_id,
                agent_id=manager_agent_id,
                task_id=task_id,
                event=event,
                event_id=event_id,
                payload=payload,
            )
    except IntegrityError:
        return False
    return True


def find(dispatch_id: UUID) -> WebhookDelivery | None:
    return (
        WebhookDelivery.objects.select_related("agent", "subscription")
        .filter(dispatch_id=dispatch_id)
        .first()
    )


def claim_attempt(delivery_id: int, attempts_seen: int) -> bool:
    """pending → sending, counting the attempt. False when another job got
    there first (the status or the count moved since it was read).

    `updated_at` is stamped here: it is when the attempt started, which is
    what reclaim_stale measures."""
    claimed = WebhookDelivery.objects.filter(
        pk=delivery_id, status=PENDING, attempts=attempts_seen
    ).update(
        status=SENDING,
        attempts=attempts_seen + 1,
        next_attempt_at=None,
        updated_at=timezone.now(),
    )
    return claimed == 1


def reclaim_stale(delivery_id: int, started_before: datetime) -> bool:
    """sending → pending for an attempt that started before `started_before`:
    the worker sending it died (no POST outlives the timeout). The attempt
    count stays, so the lost attempt still counts. False when the row is not
    such a stale attempt (finished, or still in its time)."""
    reclaimed = WebhookDelivery.objects.filter(
        pk=delivery_id, status=SENDING, updated_at__lt=started_before
    ).update(status=PENDING, updated_at=timezone.now())
    return reclaimed == 1


def _finish_attempt(delivery_id: int, attempt: int, **fields: object) -> None:
    # Keyed on the attempt number too: a slow attempt whose row was reclaimed
    # and claimed again must not overwrite the newer attempt's result.
    WebhookDelivery.objects.filter(pk=delivery_id, status=SENDING, attempts=attempt).update(
        updated_at=timezone.now(), **fields
    )


def mark_delivered(delivery_id: int, attempt: int, status_code: int) -> None:
    _finish_attempt(
        delivery_id,
        attempt,
        status=DeliveryStatus.DELIVERED.value,
        last_status_code=status_code,
        last_error="",
        delivered_at=timezone.now(),
    )


def mark_retry(
    delivery_id: int,
    attempt: int,
    status_code: int | None,
    error: str,
    next_attempt_at: datetime,
) -> None:
    _finish_attempt(
        delivery_id,
        attempt,
        status=PENDING,
        last_status_code=status_code,
        last_error=error[:200],
        next_attempt_at=next_attempt_at,
    )


def mark_failed(delivery_id: int, attempt: int, status_code: int | None, error: str) -> None:
    _finish_attempt(
        delivery_id,
        attempt,
        status=DeliveryStatus.FAILED.value,
        last_status_code=status_code,
        last_error=error[:200],
    )


def fail_pending_of_board(board_id: int, reason: str) -> int:
    """pending → failed, with `reason`, for every delivery of a task of the
    board (K157.3); how many. One in "sending" is left to its worker, which
    closes it the same way if it is retried."""
    return WebhookDelivery.objects.filter(status=PENDING, task__column__board_id=board_id).update(
        status=DeliveryStatus.FAILED.value, last_error=reason[:200], updated_at=timezone.now()
    )


def fail_pending(delivery_id: int, reason: str) -> bool:
    """pending → failed, with `reason`, without an attempt. False when the
    delivery was not pending (another job took it)."""
    failed = WebhookDelivery.objects.filter(pk=delivery_id, status=PENDING).update(
        status=DeliveryStatus.FAILED.value, last_error=reason[:200], updated_at=timezone.now()
    )
    return failed == 1


def _direct() -> "QuerySet[WebhookDelivery]":
    """Deliveries to agents' own webhooks. A workspace webhook delivery is
    the webhook's, not its manager agent's: its health is on the webhook."""
    return WebhookDelivery.objects.filter(subscription__isnull=True)


def latest_per_agent(workspace_id: int) -> list[WebhookDelivery]:
    """The newest delivery of each agent of the workspace (one query,
    Postgres DISTINCT ON). Agents without deliveries are absent."""
    return list(
        _direct()
        .filter(agent__workspace_id=workspace_id)
        .order_by("agent_id", "-created_at", "-pk")
        .distinct("agent_id")
    )


def latest_per_agent_on_task(task_id: int) -> list[WebhookDelivery]:
    """The newest delivery of each agent on the task, by agent name, with
    the agent loaded (one query; Postgres DISTINCT ON, then sorted here
    because DISTINCT ON fixes the leading ORDER BY)."""
    rows = (
        _direct()
        .select_related("agent")
        .filter(task_id=task_id)
        .order_by("agent_id", "-created_at", "-pk")
        .distinct("agent_id")
    )
    return sorted(rows, key=lambda row: (row.agent.name.casefold(), row.agent_id))


def list_for_agent(agent_id: int, task_id: int | None, limit: int) -> list[WebhookDelivery]:
    """The agent's deliveries, newest first, optionally of one task."""
    rows = _direct().filter(agent_id=agent_id)
    if task_id is not None:
        rows = rows.filter(task_id=task_id)
    return list(rows.order_by("-created_at", "-pk")[:limit])

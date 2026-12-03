"""The analytics outbox (K206): the one place the app records an event.

A producer's use case calls record() inside its own transaction, as it
calls dispatches' queue_gateway. The row commits or rolls back with the
change it describes; the job runs after the commit and carries the row id
only (CLAUDE.md, "Idempotency").
"""

from datetime import datetime
from uuid import uuid4

from django.db import transaction
from django.utils.timezone import now
from django_q.tasks import async_task

from apps.analytics.domain.events import AnalyticsEvent, amplitude_event
from apps.analytics.domain.exceptions import OutboxEventNotFound
from apps.analytics.gateways import amplitude_gateway
from apps.analytics.models import OutboxEvent

SEND = "apps.analytics.worker.send_event"


def record(event: AnalyticsEvent) -> None:
    """Keep the event and queue its sending. Without AMPLITUDE_API_KEY it
    does nothing: dev and the tests never record. `robust`: a queue that
    fails must not fail the producer's request, which already committed;
    the row stays pending."""
    if not amplitude_gateway.is_configured():
        return
    insert_id = uuid4()
    row = OutboxEvent.objects.create(
        insert_id=insert_id, payload=amplitude_event(event, str(insert_id))
    )
    transaction.on_commit(lambda: queue_send(row.pk), robust=True)


def queue_send(row_id: int) -> None:
    async_task(SEND, row_id)


def pending_ids_created_between(start: datetime, end: datetime) -> list[int]:
    """Rows neither sent nor refused, written in [start, end), oldest first."""
    return list(
        OutboxEvent.objects.filter(
            sent_at__isnull=True,
            failed_at__isnull=True,
            created_at__gte=start,
            created_at__lt=end,
        )
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def delete_created_before(cutoff: datetime) -> int:
    deleted, _ = OutboxEvent.objects.filter(created_at__lt=cutoff).delete()
    return deleted


def get(row_id: int) -> OutboxEvent:
    try:
        return OutboxEvent.objects.get(pk=row_id)
    except OutboxEvent.DoesNotExist as exc:
        raise OutboxEventNotFound() from exc


def mark_sent(row_id: int) -> bool:
    """Compare-and-set NULL -> now on sent_at: True for the one run that
    marks it, False when another run already did."""
    return OutboxEvent.objects.filter(pk=row_id, sent_at__isnull=True).update(sent_at=now()) == 1


def mark_failed(row_id: int) -> None:
    OutboxEvent.objects.filter(pk=row_id, failed_at__isnull=True).update(failed_at=now())

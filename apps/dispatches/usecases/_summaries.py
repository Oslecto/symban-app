from typing import TYPE_CHECKING

from apps.dispatches.domain.summaries import DeliverySummary

if TYPE_CHECKING:
    from apps.dispatches.models import WebhookDelivery


def summarize(row: "WebhookDelivery") -> DeliverySummary:
    return DeliverySummary(
        dispatch_id=str(row.dispatch_id),
        event=row.event,
        task_id=row.task_id,
        status=row.status,
        attempts=row.attempts,
        last_status_code=row.last_status_code,
        last_error=row.last_error,
        created_at=row.created_at,
        next_attempt_at=row.next_attempt_at,
        delivered_at=row.delivered_at,
    )

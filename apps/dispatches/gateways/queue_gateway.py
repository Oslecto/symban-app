"""The django-q2 queue (ORM broker). Both functions defer to on_commit: a
job must never run before the row it names is committed, nor after a
rollback (CLAUDE.md, "Idempotency"). Jobs carry the dispatch id only."""

from datetime import datetime
from uuid import UUID

from django.db import transaction
from django_q.models import Schedule
from django_q.tasks import async_task, schedule

DELIVER = "apps.dispatches.worker.deliver_webhook"


def enqueue_delivery(dispatch_id: UUID) -> None:
    transaction.on_commit(lambda: async_task(DELIVER, str(dispatch_id)))


def schedule_delivery(dispatch_id: UUID, run_at: datetime) -> None:
    """One later attempt. A ONCE schedule is deleted after it runs."""
    transaction.on_commit(
        lambda: schedule(DELIVER, str(dispatch_id), schedule_type=Schedule.ONCE, next_run=run_at)
    )

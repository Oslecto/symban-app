"""The django-q2 queue for deliveries. on_commit: the job never runs before
its delivery row is committed, nor after a rollback (CLAUDE.md,
"Idempotency"). The job carries the delivery id only."""

from django.db import transaction
from django_q.tasks import async_task

APPLY = "apps.integrations.worker.apply_delivery"
APPLY_EMAIL = "apps.integrations.worker.apply_email_delivery"


def enqueue_apply(delivery_id: int) -> None:
    transaction.on_commit(lambda: async_task(APPLY, delivery_id))


def enqueue_apply_email(delivery_id: int) -> None:
    """An email's delivery (K136.2): the worker reads the email first."""
    transaction.on_commit(lambda: async_task(APPLY_EMAIL, delivery_id))

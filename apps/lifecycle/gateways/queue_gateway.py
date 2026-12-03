"""The django-q2 queue for the lifecycle emails (K322). on_commit: a job
must never run before its row is committed, nor after a rollback
(CLAUDE.md, "Idempotency"). The job carries the row id only."""

from django.db import transaction
from django_q.tasks import async_task

SEND = "apps.lifecycle.worker.send_lifecycle_email"


def enqueue_send(email_id: int) -> None:
    transaction.on_commit(lambda: async_task(SEND, email_id))

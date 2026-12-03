"""The django-q2 queue for password reset emails (K117). on_commit: the job
must never run before its row is committed, nor after a rollback
(CLAUDE.md, "Idempotency"). The job carries the row id only."""

from django.db import transaction
from django_q.tasks import async_task

SEND = "apps.accounts.worker.send_reset_email"


def enqueue_reset_email(reset_email_id: int) -> None:
    transaction.on_commit(lambda: async_task(SEND, reset_email_id))

"""The django-q2 queue for invitation (K141.2) and sign-up (K166.1) emails.
on_commit: the job must never run before its row is committed, nor after
a rollback (CLAUDE.md, "Idempotency"). The job carries the row id only."""

from django.db import transaction
from django_q.tasks import async_task

SEND = "apps.workspaces.worker.send_invitation_email"
SEND_SIGNUP = "apps.workspaces.worker.send_signup_email"


def enqueue_invitation_email(invitation_id: int) -> None:
    transaction.on_commit(lambda: async_task(SEND, invitation_id))


def enqueue_signup_email(pending_id: int) -> None:
    transaction.on_commit(lambda: async_task(SEND_SIGNUP, pending_id))

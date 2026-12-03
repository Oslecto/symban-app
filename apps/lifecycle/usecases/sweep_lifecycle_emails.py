"""The hourly sweep of the lifecycle emails (K322, Schedule in migration
0003). Idempotent: it recomputes who is due on every run, and the unique
(person, kind) row and the job's claim keep it at one email each."""

from django.conf import settings
from django.db import transaction
from django.utils.timezone import now

from apps.lifecycle.domain.timing import MAX_ATTEMPTS, RETRY_AFTER
from apps.lifecycle.gateways import lifecycle_email_gateway, queue_gateway
from apps.lifecycle.usecases import due_emails


def execute() -> int:
    """Write a pending row for every email due now, then queue one job per
    pending row that may be attempted (new, or its last attempt failed more
    than RETRY_AFTER ago, with attempts left). Returns how many it queued.
    While the emails are off nothing is written nor queued, so turning them
    on later skips nobody."""
    if not settings.LIFECYCLE_EMAILS_ENABLED:
        return 0
    due = due_emails.execute()
    with transaction.atomic():
        lifecycle_email_gateway.record(due)
        email_ids = lifecycle_email_gateway.retryable_ids(
            stale_before=now() - RETRY_AFTER, max_attempts=MAX_ATTEMPTS
        )
        for email_id in email_ids:
            queue_gateway.enqueue_send(email_id)
    return len(email_ids)

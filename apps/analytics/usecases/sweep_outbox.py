"""The 15-minute sweep of the analytics outbox (K206.2), run by a django-q
Schedule (migration 0002)."""

from django.utils.timezone import now

from apps.analytics.domain.outbox import KEEP_FOR, RESEND_AFTER, RESEND_WITHIN, SweepResult
from apps.analytics.gateways import outbox_gateway


def execute() -> SweepResult:
    """Delete the rows older than KEEP_FOR, then queue again the pending
    rows that lost their job: older than RESEND_AFTER, younger than
    RESEND_WITHIN.

    Idempotent: a row queued twice (two sweeps, or a sweep and its first
    job) is sent once, because send_event skips a row already sent and
    marks it with a compare-and-set; a resend that still reaches Amplitude
    carries the same insert_id, which Amplitude drops.
    """
    at = now()
    purged = outbox_gateway.delete_created_before(at - KEEP_FOR)
    pending = outbox_gateway.pending_ids_created_between(at - RESEND_WITHIN, at - RESEND_AFTER)
    for row_id in pending:
        outbox_gateway.queue_send(row_id)
    return SweepResult(queued=len(pending), purged=purged)

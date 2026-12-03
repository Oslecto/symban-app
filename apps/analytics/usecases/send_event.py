"""The worker's half of an analytics event (K206): send one outbox row to
Amplitude, at most once as far as Amplitude can tell."""

from apps.analytics.domain.exceptions import AnalyticsRejected
from apps.analytics.gateways import amplitude_gateway, outbox_gateway


def execute(row_id: int) -> bool:
    """Send the event this row keeps. True when this run marked it sent.
    False when the row was already sent or refused (a replay).

    Sends first and marks after: a run that dies in between leaves the row
    pending, and the resend carries the same insert_id, which Amplitude
    drops. Marking first would lose the event instead.

    Raises OutboxEventNotFound; AnalyticsRejected after marking the row
    failed (a resend would be refused again); AnalyticsUnavailable with the
    row left pending, for a later run.
    """
    row = outbox_gateway.get(row_id)
    if row.sent_at is not None or row.failed_at is not None:
        return False
    try:
        amplitude_gateway.send(row.payload)
    except AnalyticsRejected:
        outbox_gateway.mark_failed(row.pk)
        raise
    return outbox_gateway.mark_sent(row.pk)

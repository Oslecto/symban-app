"""django-q2 adapter: parse the job payload, call the use case, translate
domain exceptions (CLAUDE.md, "Layers"). Two jobs: sending one outbox row,
and the 15-minute sweep (Schedule, migration 0002; idempotent).

AnalyticsUnavailable and anything else (database down) propagate, so the
failure shows in the task log; with max_attempts=1 it is not retried
automatically, the row stays pending, and sending it again is safe
(send_event skips a row already sent; Amplitude drops a repeated
insert_id). AnalyticsRejected is a warning, not a failed job: the row is
marked failed and a resend would be refused again.
"""

import logging

from apps.analytics.domain.exceptions import AnalyticsRejected, OutboxEventNotFound
from apps.analytics.usecases import send_event as send_event_usecase
from apps.analytics.usecases import sweep_outbox as sweep_outbox_usecase
from core.observability import report_job_failure

logger = logging.getLogger(__name__)


@report_job_failure
def send_event(row_id: int) -> None:
    try:
        send_event_usecase.execute(row_id)
    except OutboxEventNotFound:
        logger.warning("send_event: row %s not found; job discarded.", row_id)
    except AnalyticsRejected as exc:
        logger.warning("send_event: row %s refused by Amplitude (HTTP %s).", row_id, exc.status)


@report_job_failure
def sweep_outbox() -> None:
    result = sweep_outbox_usecase.execute()
    logger.info(
        "sweep_outbox: queued %d pending events, purged %d old ones.",
        result.queued,
        result.purged,
    )

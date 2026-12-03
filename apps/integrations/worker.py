"""django-q2 adapter: parse the job payload, call the use case, translate
domain exceptions (CLAUDE.md, "Layers"). Three jobs: applying one accepted
delivery, applying one email's delivery (K136.2), and the daily sweep
(Schedule, migration 0003; idempotent).

Anything else (database down) propagates, so the failure shows in the task
log; with max_attempts=1 it is not retried automatically, and requeueing
it (`manage.py failed_jobs`) is safe (both apply jobs take the delivery with a
compare-and-set; an email whose read failed because Resend was unreachable
is read again). No log line here carries a delivery's content.
"""

import logging

from apps.integrations.domain.exceptions import DeliveryNotFound
from apps.integrations.usecases import apply_delivery as apply_delivery_usecase
from apps.integrations.usecases import apply_email_delivery as apply_email_delivery_usecase
from apps.integrations.usecases import sweep_integration_deliveries
from core.observability import report_job_failure

logger = logging.getLogger(__name__)


@report_job_failure
def apply_delivery(delivery_id: int) -> None:
    try:
        apply_delivery_usecase.execute(delivery_id)
    except DeliveryNotFound:
        logger.warning("apply_delivery: delivery %s not found; job discarded.", delivery_id)


@report_job_failure
def apply_email_delivery(delivery_id: int) -> None:
    try:
        apply_email_delivery_usecase.execute(delivery_id)
    except DeliveryNotFound:
        logger.warning("apply_email_delivery: delivery %s not found; job discarded.", delivery_id)


@report_job_failure
def sweep_deliveries() -> None:
    deleted = sweep_integration_deliveries.execute()
    logger.info("sweep_deliveries: deleted %d integration deliveries.", deleted)

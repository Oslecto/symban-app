"""django-q2 adapter: parse the job payload, call the use case, translate
domain exceptions (CLAUDE.md, "Layers").

Anything else (database down) propagates, so the failure shows in the
task log; with max_attempts=1 it is not retried automatically, and
requeueing it (`manage.py failed_jobs`) is safe (deliver_dispatch is idempotent).
"""

import logging
from uuid import UUID

from apps.dispatches.domain.exceptions import DispatchNotFound
from apps.dispatches.usecases import deliver_dispatch
from core.observability import report_job_failure

logger = logging.getLogger(__name__)


@report_job_failure
def deliver_webhook(dispatch_id: str) -> None:
    try:
        deliver_dispatch.execute(UUID(dispatch_id))
    except DispatchNotFound:
        logger.warning("deliver_webhook: dispatch %s not found; job discarded.", dispatch_id)

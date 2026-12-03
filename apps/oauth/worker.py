"""django-q2 adapter (CLAUDE.md, "Layers"): the scheduled OAuth sweep.

A failure propagates so it shows in the task log; the next daily run (or a
requeue with `manage.py failed_jobs`) is safe, the sweep being idempotent.
"""

import logging

from apps.oauth.usecases import sweep_oauth_clients
from core.observability import report_job_failure

logger = logging.getLogger(__name__)


@report_job_failure
def sweep() -> None:
    deleted = sweep_oauth_clients.execute()
    logger.info("oauth sweep: deleted %d unconnected clients and expired tokens.", deleted)

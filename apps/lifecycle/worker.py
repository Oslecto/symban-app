"""django-q2 adapter of the lifecycle app (CLAUDE.md, "Layers"): parse the
job payload, call the use case, translate domain exceptions. Four jobs:
the onboarding events (K326.5: sending one row, and the 10-minute sweep)
and the activation and reactivation emails (K322: one email, and the
hourly sweep). Every Schedule is created by a migration; every sweep is
idempotent.

Anything unexpected (database down) propagates, so the failure shows in the
task log and in Sentry; with max_attempts=1 it is not retried automatically.
An onboarding event stays pending or sending and its sweep sends it again
safely. An email's failures (EmailNotSent, EmailRejected, PlaceholderInEmail,
EmailNotConfigured) propagate too; the next email sweep queues it again
only while attempts are left (send_lifecycle_email records each one on the
row first).
"""

import logging

from apps.lifecycle.domain.exceptions import LifecycleEmailNotFound
from apps.lifecycle.usecases import send_lifecycle_email as send_email
from apps.lifecycle.usecases import send_onboarding_event as send_usecase
from apps.lifecycle.usecases import sweep_lifecycle_emails as sweep
from apps.lifecycle.usecases import sweep_onboarding_events as sweep_usecase
from core.observability import report_job_failure

logger = logging.getLogger(__name__)


@report_job_failure
def send_onboarding_event(row_id: int) -> None:
    send_usecase.execute(row_id)


@report_job_failure
def sweep_onboarding_events() -> None:
    result = sweep_usecase.execute()
    logger.info(
        "sweep_onboarding_events: queued %d events, gave up on %d.",
        result.queued,
        result.given_up,
    )


@report_job_failure
def send_lifecycle_email(email_id: int) -> None:
    try:
        send_email.execute(email_id)
    except LifecycleEmailNotFound:
        logger.warning("send_lifecycle_email: row %s not found; job discarded.", email_id)


@report_job_failure
def sweep_lifecycle_emails() -> None:
    queued = sweep.execute()
    logger.info("sweep_lifecycle_emails: queued %d lifecycle emails.", queued)

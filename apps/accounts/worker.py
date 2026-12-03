"""django-q2 adapter: parse the job payload, call the use case, translate
domain exceptions (CLAUDE.md, "Layers"). Two jobs: the reset email of one
request, and the daily purge (Schedule, migration 0003; idempotent).

EmailNotSent and anything else (database down) propagate, so the failure
shows in the task log; with max_attempts=1 it is not retried
automatically, and requeueing it (`manage.py failed_jobs`) is safe
(send_password_reset_email claims the row before sending).
"""

import logging

from apps.accounts.domain.exceptions import PasswordResetEmailNotFound
from apps.accounts.usecases import purge_password_reset_emails, send_password_reset_email
from core.observability import report_job_failure

logger = logging.getLogger(__name__)


@report_job_failure
def send_reset_email(reset_email_id: int) -> None:
    try:
        send_password_reset_email.execute(reset_email_id)
    except PasswordResetEmailNotFound:
        logger.warning("send_reset_email: row %s not found; job discarded.", reset_email_id)


@report_job_failure
def purge_reset_emails() -> None:
    deleted = purge_password_reset_emails.execute()
    logger.info("purge_reset_emails: deleted %d password reset rows.", deleted)

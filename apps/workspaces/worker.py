"""django-q2 adapter of the workspaces app: parse the job payload, call the
use case, translate domain exceptions (CLAUDE.md, "Layers"). Jobs: the
invitation email (K141.2), the sign-up email and the daily purge of
sign-up rows (K166.1, Schedule in migration 0007; idempotent).

EmailNotSent and anything else (database down) propagate, so the failure
shows in the task log; with max_attempts=1 it is not retried
automatically, and requeueing it (`manage.py failed_jobs`) is safe
(send_invitation_email claims the version before sending, and
send_signup_email the row). A job whose row is gone, or that is still
queued when INVITATIONS_ENABLED or SIGNUP_ENABLED is turned off, is
discarded with a warning. Logs name the row by id only, never its email
or link.
"""

import logging

from apps.workspaces.domain.exceptions import InvitationNotFound, PendingSignupNotFound
from apps.workspaces.gateways import invitation_gateway, signup_gateway
from apps.workspaces.usecases import purge_pending_signups as purge_signups
from apps.workspaces.usecases import send_invitation_email as send_invitation
from apps.workspaces.usecases import send_signup_email as send_signup
from core.observability import report_job_failure

logger = logging.getLogger(__name__)


@report_job_failure
def send_invitation_email(invitation_id: int) -> None:
    # Before the claim: a job queued while invites were on must not send
    # once they are switched off, and must not burn the version.
    if not invitation_gateway.enabled():
        logger.warning(
            "send_invitation_email: invitations are off; job for invitation %s discarded.",
            invitation_id,
        )
        return
    try:
        send_invitation.execute(invitation_id)
    except InvitationNotFound:
        logger.warning(
            "send_invitation_email: invitation %s not found; job discarded.", invitation_id
        )


@report_job_failure
def send_signup_email(pending_id: int) -> None:
    # Before the claim: switching sign-up off during an abuse wave stops
    # the emails already queued too.
    if not signup_gateway.enabled():
        logger.warning(
            "send_signup_email: sign-up is off; job for signup %s discarded.", pending_id
        )
        return
    try:
        send_signup.execute(pending_id)
    except PendingSignupNotFound:
        logger.warning("send_signup_email: signup %s not found; job discarded.", pending_id)


@report_job_failure
def purge_pending_signups() -> None:
    deleted = purge_signups.execute()
    logger.info("purge_pending_signups: deleted %d sign-up rows.", deleted)

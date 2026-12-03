"""The worker's half of an onboarding event (K326.5): one signed POST to
the integration's public URL."""

import logging

from django.utils.timezone import now

from apps.lifecycle.domain.exceptions import EventsUnanswered
from apps.lifecycle.domain.onboarding import OnboardingStatus, SendOutcome, error_name, outcome
from apps.lifecycle.gateways import onboarding_event_gateway, onboarding_webhook_gateway

logger = logging.getLogger(__name__)

_STATUS = {
    SendOutcome.SENT: OnboardingStatus.SENT,
    SendOutcome.RETRY: OnboardingStatus.PENDING,
    SendOutcome.FAILED: OnboardingStatus.FAILED,
}


def execute(row_id: int) -> OnboardingStatus | None:
    """Claim the row (compare-and-set pending -> sending), POST it and
    record what the answer means: sent (200 duplicate, 202 accepted), back
    to pending for the sweep (no answer, 429, 5xx) or failed (401, 404,
    410, 413, 415: the integration's configuration). Returns the row's new
    status; None when the row is gone, sent, failed or another run has it
    (a replay posts nothing).

    The POST comes before the mark: a run that dies in between leaves the
    row `sending`, and the sweep's repeat carries the same X-Request-Id,
    which the integration answers as a duplicate. Never logs the body nor
    the email.
    """
    payload = onboarding_event_gateway.claim(row_id, now())
    if payload is None:
        return None
    try:
        status: int | None = onboarding_webhook_gateway.post(payload)
        error = error_name(status)
    except EventsUnanswered as exc:
        status, error = None, error_name(None, timed_out=exc.timed_out)
    result = _STATUS[outcome(status)]
    if result is OnboardingStatus.FAILED:
        logger.warning(
            "Onboarding event %s refused by the integration (%s): check its URL and secret.",
            row_id,
            error,
        )
    onboarding_event_gateway.finish(
        row_id, result, "" if result is OnboardingStatus.SENT else error, now()
    )
    return result

"""The 10-minute sweep of the onboarding events outbox (K326.5), run by a
django-q Schedule (migration)."""

from dataclasses import dataclass

from django.utils.timezone import now

from apps.lifecycle.domain.onboarding import STUCK_AFTER, gives_up
from apps.lifecycle.gateways import onboarding_event_gateway


@dataclass(frozen=True)
class SweepResult:
    queued: int
    given_up: int


def execute() -> SweepResult:
    """Queue again the rows not sent: pending ones, and `sending` ones
    claimed more than STUCK_AFTER ago (released to pending first, so their
    job can claim them). A row out of attempts or a day old is marked
    failed instead, for good.

    Idempotent: a row queued twice is posted once (send_onboarding_event
    claims it with a compare-and-set), and a repeat that still reaches the
    integration carries the same X-Request-Id, a duplicate there.
    """
    at = now()
    stuck_before = at - STUCK_AFTER
    rows = onboarding_event_gateway.unsent(stuck_before)
    dead = [row.pk for row in rows if gives_up(row.attempts, row.occurred_at, at)]
    retried = [row.pk for row in rows if row.pk not in dead]
    onboarding_event_gateway.give_up(dead, stuck_before)
    onboarding_event_gateway.release(retried, stuck_before)
    for row_id in retried:
        onboarding_event_gateway.queue_send(row_id)
    return SweepResult(queued=len(retried), given_up=len(dead))

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from django.utils.timezone import now
from django_q.conf import Conf

from apps.lifecycle._onboarding_helpers import an_event, queued_ids, row_of
from apps.lifecycle.domain.onboarding import GIVE_UP_AFTER, MAX_ATTEMPTS, STUCK_AFTER
from apps.lifecycle.gateways import onboarding_event_gateway
from apps.lifecycle.usecases import sweep_onboarding_events
from apps.lifecycle.usecases.sweep_onboarding_events import SweepResult

if TYPE_CHECKING:
    from apps.lifecycle.models import OnboardingEvent


@pytest.fixture(autouse=True)
def _queue_jobs_instead_of_running_them(monkeypatch: pytest.MonkeyPatch) -> None:
    """Dev settings run django-q jobs inline (`sync`): here a job must land
    in the queue, so the test sees what the sweep queued."""
    monkeypatch.setattr(Conf, "SYNC", False)


@pytest.mark.integration
@pytest.mark.django_db
class TestSweep:
    def test_queues_a_pending_row_again(self) -> None:
        row = an_event(attempts=1, last_error="http_503")

        result = sweep_onboarding_events.execute()

        assert (result, queued_ids()) == (SweepResult(queued=1, given_up=0), [row.pk])

    def test_releases_a_row_stuck_sending_and_queues_it(self) -> None:
        row = an_event(status="sending", attempts=1, claimed_at=now() - STUCK_AFTER * 2)

        sweep_onboarding_events.execute()

        assert (queued_ids(), row_of(row).status) == ([row.pk], "pending")

    def test_leaves_a_row_being_sent_right_now(self) -> None:
        row = an_event(status="sending", attempts=1, claimed_at=now())

        result = sweep_onboarding_events.execute()

        assert (result, queued_ids(), row_of(row).status) == (
            SweepResult(queued=0, given_up=0),
            [],
            "sending",
        )

    @pytest.mark.parametrize("status", ["sent", "failed"])
    def test_leaves_a_finished_row(self, status: str) -> None:
        row = an_event(status=status)

        sweep_onboarding_events.execute()

        assert (queued_ids(), row_of(row).status) == ([], status)

    def test_gives_up_after_the_last_attempt(self) -> None:
        row = an_event(attempts=MAX_ATTEMPTS)

        result = sweep_onboarding_events.execute()

        assert (result, queued_ids(), row_of(row).status) == (
            SweepResult(queued=0, given_up=1),
            [],
            "failed",
        )

    def test_gives_up_on_a_row_stuck_for_a_day(self) -> None:
        row = an_event(
            status="sending",
            attempts=1,
            claimed_at=now() - STUCK_AFTER * 2,
            occurred_at=now() - GIVE_UP_AFTER - timedelta(minutes=1),
        )

        sweep_onboarding_events.execute()

        assert row_of(row).status == "failed"

    def test_never_gives_up_on_a_row_a_job_claimed_meanwhile(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The sweep read the row pending and past its day; before it marks
        it failed, a job claims it and is sending it now: that row is the
        job's to finish."""
        row = an_event(occurred_at=now() - GIVE_UP_AFTER - timedelta(minutes=1))
        read_unsent = onboarding_event_gateway.unsent

        def a_job_claims_it_meanwhile(stuck_before: datetime) -> list["OnboardingEvent"]:
            rows = read_unsent(stuck_before)
            onboarding_event_gateway.claim(row.pk, now())
            return rows

        monkeypatch.setattr(onboarding_event_gateway, "unsent", a_job_claims_it_meanwhile)

        sweep_onboarding_events.execute()

        assert row_of(row).status == "sending"

    def test_idempotent_sweep_each_run_queues_the_row_once(self) -> None:
        row = an_event()

        sweep_onboarding_events.execute()
        sweep_onboarding_events.execute()

        assert (queued_ids(), row_of(row).status) == ([row.pk, row.pk], "pending")

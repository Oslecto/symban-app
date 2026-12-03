from datetime import timedelta

import pytest

from apps.analytics._amplitude_helpers import FakeAmplitude
from apps.analytics._outbox_helpers import a_pending_row, age
from apps.analytics.domain.outbox import KEEP_FOR, RESEND_AFTER, RESEND_WITHIN
from apps.analytics.gateways import outbox_gateway
from apps.analytics.gateways.test_outbox_gateway import queued_row_ids
from apps.analytics.models import OutboxEvent
from apps.analytics.usecases import send_event, sweep_outbox

A_MINUTE = timedelta(minutes=1)


def a_row(aged_by: timedelta) -> OutboxEvent:
    row = a_pending_row()
    age(row.pk, by=aged_by)
    return row


def run_queued_jobs() -> None:
    """What the worker does with the queue: one send_event per job."""
    for row_id in queued_row_ids():
        send_event.execute(row_id)


@pytest.mark.integration
@pytest.mark.django_db
class TestSweepOutbox:
    def test_queues_again_only_the_pending_rows_inside_the_window(self, amplitude_on: str) -> None:
        too_young = a_row(RESEND_AFTER - A_MINUTE)
        lost = a_row(RESEND_AFTER + A_MINUTE)
        almost_a_day = a_row(RESEND_WITHIN - A_MINUTE)
        sent = a_row(RESEND_AFTER + A_MINUTE)
        outbox_gateway.mark_sent(sent.pk)
        refused = a_row(RESEND_AFTER + A_MINUTE)
        outbox_gateway.mark_failed(refused.pk)
        given_up = a_row(RESEND_WITHIN + A_MINUTE)

        result = sweep_outbox.execute()

        assert queued_row_ids() == [lost.pk, almost_a_day.pk]
        assert result.queued == 2
        assert {too_young.pk, given_up.pk}.isdisjoint(queued_row_ids())

    def test_purges_only_the_rows_older_than_seven_days(self, amplitude_on: str) -> None:
        old = a_row(KEEP_FOR + A_MINUTE)
        old_and_sent = a_row(KEEP_FOR + A_MINUTE)
        outbox_gateway.mark_sent(old_and_sent.pk)
        kept = a_row(KEEP_FOR - A_MINUTE)

        result = sweep_outbox.execute()

        assert result.purged == 2
        assert list(OutboxEvent.objects.values_list("pk", flat=True)) == [kept.pk]
        assert old.pk not in queued_row_ids()

    def test_replay_sweep_twice_sends_each_lost_row_once(
        self, fake_amplitude: FakeAmplitude
    ) -> None:
        lost = a_row(RESEND_AFTER + A_MINUTE)
        a_row(RESEND_AFTER - A_MINUTE)

        sweep_outbox.execute()
        sweep_outbox.execute()
        assert queued_row_ids() == [lost.pk, lost.pk]
        run_queued_jobs()

        assert fake_amplitude.events == [lost.payload]
        lost.refresh_from_db()
        assert lost.sent_at is not None

    def test_replay_sweep_after_the_send_queues_nothing_more(
        self, fake_amplitude: FakeAmplitude
    ) -> None:
        a_row(RESEND_AFTER + A_MINUTE)
        sweep_outbox.execute()
        run_queued_jobs()

        second = sweep_outbox.execute()

        assert second.queued == 0
        assert len(fake_amplitude.events) == 1

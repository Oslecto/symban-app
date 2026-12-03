import pytest

from apps.analytics._amplitude_helpers import FakeAmplitude, Reply
from apps.analytics._outbox_helpers import a_pending_row
from apps.analytics.domain.exceptions import (
    AnalyticsRejected,
    AnalyticsUnavailable,
    OutboxEventNotFound,
)
from apps.analytics.models import OutboxEvent
from apps.analytics.usecases import send_event


@pytest.mark.integration
@pytest.mark.django_db
class TestSendEvent:
    def test_sends_the_stored_payload_and_marks_the_row_sent(
        self, fake_amplitude: FakeAmplitude
    ) -> None:
        row = a_pending_row()

        assert send_event.execute(row.pk) is True

        assert fake_amplitude.events == [row.payload]
        row.refresh_from_db()
        assert row.sent_at is not None
        assert row.failed_at is None

    def test_idempotent_send_twice_posts_once(self, fake_amplitude: FakeAmplitude) -> None:
        row = a_pending_row()

        first = send_event.execute(row.pk)
        second = send_event.execute(row.pk)

        assert (first, second) == (True, False)
        assert len(fake_amplitude.requests) == 1
        assert OutboxEvent.objects.filter(sent_at__isnull=False).count() == 1

    def test_a_refused_event_is_marked_failed_and_never_sent_again(
        self, fake_amplitude: FakeAmplitude
    ) -> None:
        row = a_pending_row()
        fake_amplitude.replies.append(Reply(400))

        with pytest.raises(AnalyticsRejected):
            send_event.execute(row.pk)
        assert send_event.execute(row.pk) is False

        assert len(fake_amplitude.requests) == 1
        row.refresh_from_db()
        assert (row.sent_at, row.failed_at is not None) == (None, True)

    def test_an_unavailable_amplitude_leaves_the_row_pending_for_a_later_run(
        self, fake_amplitude: FakeAmplitude
    ) -> None:
        row = a_pending_row()
        fake_amplitude.replies.append(Reply(503))

        with pytest.raises(AnalyticsUnavailable):
            send_event.execute(row.pk)
        row.refresh_from_db()
        assert (row.sent_at, row.failed_at) == (None, None)

        assert send_event.execute(row.pk) is True
        # The same insert_id both times: Amplitude counts it once.
        assert [e["insert_id"] for e in fake_amplitude.events] == [str(row.insert_id)] * 2

    def test_a_row_that_is_gone_is_not_found(self, fake_amplitude: FakeAmplitude) -> None:
        with pytest.raises(OutboxEventNotFound):
            send_event.execute(424242)

        assert fake_amplitude.requests == []

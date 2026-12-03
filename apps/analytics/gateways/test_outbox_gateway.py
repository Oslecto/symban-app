from datetime import UTC, datetime

import pytest
from django.db import transaction
from django_q.models import OrmQ
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.analytics.domain.events import CHECK_EVENT, AnalyticsEvent
from apps.analytics.gateways import outbox_gateway
from apps.analytics.models import OutboxEvent

AT = datetime(2026, 11, 19, 20, 0, tzinfo=UTC)


def an_event() -> AnalyticsEvent:
    return AnalyticsEvent(CHECK_EVENT, time=AT, user_id=7, workspace_id=3)


def queued_row_ids() -> list[int]:
    """The row ids of the send_event jobs in django-q's ORM broker."""
    return [
        job.task["args"][0] for job in OrmQ.objects.all() if job.task["func"] == outbox_gateway.SEND
    ]


@pytest.mark.integration
@pytest.mark.django_db
class TestRecord:
    def test_records_nothing_without_the_api_key(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        with django_capture_on_commit_callbacks(execute=True) as callbacks:
            outbox_gateway.record(an_event())

        assert OutboxEvent.objects.count() == 0
        assert callbacks == []
        assert queued_row_ids() == []

    @pytest.mark.usefixtures("amplitude_on")
    def test_keeps_the_amplitude_payload_and_queues_its_id_after_the_commit(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        with django_capture_on_commit_callbacks() as callbacks:
            outbox_gateway.record(an_event())
            assert queued_row_ids() == []  # not before the commit

            [row] = OutboxEvent.objects.all()

        for callback in callbacks:
            callback()
        assert queued_row_ids() == [row.pk]
        assert row.payload == {
            "event_type": CHECK_EVENT,
            "user_id": "7",
            "time": 1795118400000,
            "insert_id": str(row.insert_id),
            "event_properties": {"workspace_id": 3},
            "groups": {"workspace": "3"},
        }
        assert (row.sent_at, row.failed_at) == (None, None)

    @pytest.mark.usefixtures("amplitude_on")
    def test_a_rolled_back_change_leaves_no_event_and_no_job(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        with (
            django_capture_on_commit_callbacks(execute=True) as callbacks,
            pytest.raises(RuntimeError),
            transaction.atomic(),
        ):
            outbox_gateway.record(an_event())
            raise RuntimeError("the producer's change failed")

        assert OutboxEvent.objects.count() == 0
        assert callbacks == []
        assert queued_row_ids() == []

    @pytest.mark.usefixtures("amplitude_on")
    def test_a_queue_that_fails_does_not_fail_the_producer(
        self,
        monkeypatch: pytest.MonkeyPatch,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        def broken_queue(*args: object) -> None:
            raise ConnectionError("broker down")

        monkeypatch.setattr(outbox_gateway, "async_task", broken_queue)

        with django_capture_on_commit_callbacks(execute=True):
            outbox_gateway.record(an_event())

        # The row stays pending; the sweep (K206.2) queues it again.
        [row] = OutboxEvent.objects.all()
        assert row.sent_at is None

    def test_each_event_gets_its_own_insert_id(self, amplitude_on: str) -> None:
        outbox_gateway.record(an_event())
        outbox_gateway.record(an_event())

        assert OutboxEvent.objects.values("insert_id").distinct().count() == 2


@pytest.mark.integration
@pytest.mark.django_db
class TestMarkSent:
    def test_only_the_first_mark_wins(self, amplitude_on: str) -> None:
        outbox_gateway.record(an_event())
        [row] = OutboxEvent.objects.all()

        assert outbox_gateway.mark_sent(row.pk) is True
        assert outbox_gateway.mark_sent(row.pk) is False
        row.refresh_from_db()
        assert row.sent_at is not None

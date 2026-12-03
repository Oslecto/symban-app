import importlib
import logging
from datetime import timedelta

import pytest
from django.apps import apps as django_apps
from django_q.models import Schedule

from apps.analytics import worker
from apps.analytics._amplitude_helpers import FakeAmplitude, Reply
from apps.analytics._outbox_helpers import a_pending_row, age
from apps.analytics.conftest import API_KEY
from apps.analytics.domain.exceptions import AnalyticsUnavailable
from apps.analytics.domain.outbox import KEEP_FOR, RESEND_AFTER

# A module name starting with a digit cannot be imported with `import`.
schedule_migration = importlib.import_module("apps.analytics.migrations.0002_schedule_sweep")


@pytest.mark.integration
@pytest.mark.django_db
class TestSendEventJob:
    def test_idempotent_send_job_replayed_posts_once(self, fake_amplitude: FakeAmplitude) -> None:
        row = a_pending_row()

        worker.send_event(row.pk)
        worker.send_event(row.pk)

        assert fake_amplitude.events == [row.payload]

    def test_discards_a_job_whose_row_is_gone(
        self, fake_amplitude: FakeAmplitude, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="apps.analytics.worker"):
            worker.send_event(424242)

        assert "row 424242 not found; job discarded" in caplog.text
        assert fake_amplitude.requests == []

    def test_a_refused_event_is_a_warning_not_a_failed_job(
        self, fake_amplitude: FakeAmplitude, caplog: pytest.LogCaptureFixture
    ) -> None:
        row = a_pending_row()
        fake_amplitude.replies.append(Reply(400))

        with caplog.at_level(logging.WARNING, logger="apps.analytics.worker"):
            worker.send_event(row.pk)

        assert f"row {row.pk} refused by Amplitude (HTTP 400)" in caplog.text
        assert API_KEY not in caplog.text

    def test_an_unavailable_amplitude_fails_the_job_for_the_task_log(
        self, fake_amplitude: FakeAmplitude
    ) -> None:
        row = a_pending_row()
        fake_amplitude.replies.append(Reply(503))

        with pytest.raises(AnalyticsUnavailable):
            worker.send_event(row.pk)


@pytest.mark.integration
@pytest.mark.django_db
class TestSweepJob:
    def test_logs_how_many_rows_it_queued_and_purged(
        self, amplitude_on: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        age(a_pending_row().pk, by=RESEND_AFTER + timedelta(minutes=1))
        age(a_pending_row().pk, by=KEEP_FOR + timedelta(minutes=1))

        with caplog.at_level(logging.INFO, logger="apps.analytics.worker"):
            worker.sweep_outbox()

        assert [r.message for r in caplog.records if r.name == "apps.analytics.worker"] == [
            "sweep_outbox: queued 1 pending events, purged 1 old ones."
        ]

    def test_the_migration_schedules_the_sweep_every_15_minutes_once(self) -> None:
        # Calls the migration's function directly: a transactional test
        # elsewhere flushes the rows migrations wrote into the reused test
        # database.
        Schedule.objects.filter(name=schedule_migration.NAME).delete()

        schedule_migration.add_schedule(django_apps, None)
        schedule_migration.add_schedule(django_apps, None)

        [schedule] = Schedule.objects.filter(name="analytics-sweep")
        assert (
            schedule.func,
            schedule.schedule_type,
            schedule.minutes,
            schedule.repeats,
        ) == ("apps.analytics.worker.sweep_outbox", Schedule.MINUTES, 15, -1)

    def test_reversing_the_migration_removes_it(self) -> None:
        schedule_migration.add_schedule(django_apps, None)

        schedule_migration.remove_schedule(django_apps, None)

        assert not Schedule.objects.filter(name="analytics-sweep").exists()

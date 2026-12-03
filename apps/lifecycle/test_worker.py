import importlib
import logging
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from django.apps import apps as django_apps
from django.core import mail
from django_q.conf import Conf
from django_q.models import Schedule

from apps.lifecycle import worker
from apps.lifecycle._onboarding_helpers import (
    SECRET,
    FakeIntegration,
    an_event,
    queued_ids,
    row_of,
    serving,
)
from apps.lifecycle._owner_helpers import an_owner, workspace_of
from apps.lifecycle.domain.emails import DueEmail, EmailKind
from apps.lifecycle.gateways import lifecycle_email_gateway
from apps.lifecycle.models import LifecycleEmail

# A module name starting with a digit cannot be imported with `import`.
schedule_migration = importlib.import_module("apps.lifecycle.migrations.0003_schedule_hourly_sweep")

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


@pytest.mark.usefixtures("emails_on")
class TestSendLifecycleEmail:
    def test_replay_of_the_job_sends_once(self) -> None:
        person = an_owner(email="ana@example.com", joined_ago=timedelta(days=2))
        lifecycle_email_gateway.record(
            [DueEmail(person.pk, workspace_of(person).pk, EmailKind.ACTIVATION)]
        )
        email = LifecycleEmail.objects.get(person=person)

        worker.send_lifecycle_email(email.pk)
        worker.send_lifecycle_email(email.pk)

        assert [m.to for m in mail.outbox] == [["ana@example.com"]]

    def test_discards_a_job_whose_row_is_gone(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="apps.lifecycle.worker"):
            worker.send_lifecycle_email(424242)

        assert "row 424242 not found; job discarded" in caplog.text
        assert mail.outbox == []


class TestHourlySweep:
    def test_is_scheduled_every_hour_and_only_once(self) -> None:
        # Calls the migration's function directly: a transactional test
        # elsewhere flushes the rows migrations wrote into the reused test
        # database.
        Schedule.objects.filter(name=schedule_migration.NAME).delete()

        schedule_migration.add_schedule(django_apps, None)
        schedule_migration.add_schedule(django_apps, None)

        [schedule] = Schedule.objects.filter(name="lifecycle-hourly-sweep")
        assert (schedule.func, schedule.schedule_type, schedule.repeats) == (
            "apps.lifecycle.worker.sweep_lifecycle_emails",
            Schedule.HOURLY,
            -1,
        )

    def test_reversing_the_migration_removes_it(self) -> None:
        schedule_migration.add_schedule(django_apps, None)

        schedule_migration.remove_schedule(django_apps, None)

        assert not Schedule.objects.filter(name="lifecycle-hourly-sweep").exists()

    @pytest.mark.usefixtures("emails_on")
    def test_the_job_logs_how_many_it_queued(self, caplog: pytest.LogCaptureFixture) -> None:
        an_owner(joined_ago=timedelta(days=2))

        with caplog.at_level(logging.INFO, logger="apps.lifecycle.worker"):
            worker.sweep_lifecycle_emails()

        assert "queued 1 lifecycle emails" in caplog.text
        assert LifecycleEmail.objects.count() == 1


@pytest.fixture
def integration(settings: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeIntegration]:
    """The integration's URL on a local server; jobs land in the queue
    instead of running inline (dev's `sync`). Any: pytest-django's settings."""
    monkeypatch.setattr(Conf, "SYNC", False)
    with serving() as fake:
        settings.ONBOARDING_EVENTS_URL = fake.url
        settings.ONBOARDING_EVENTS_SECRET = SECRET
        yield fake


@pytest.mark.integration
@pytest.mark.django_db
class TestWorker:
    def test_replay_send_onboarding_event_job_posts_once(
        self, integration: FakeIntegration
    ) -> None:
        row = an_event()

        worker.send_onboarding_event(row.pk)
        worker.send_onboarding_event(row.pk)

        assert (len(integration.received), row_of(row).status) == (1, "sent")

    def test_a_job_for_a_row_that_is_gone_does_nothing(self, integration: FakeIntegration) -> None:
        worker.send_onboarding_event(999_999)

        assert integration.received == []

    def test_the_sweep_job_queues_what_was_not_sent(
        self, integration: FakeIntegration, caplog: pytest.LogCaptureFixture
    ) -> None:
        row = an_event()

        with caplog.at_level("INFO"):
            worker.sweep_onboarding_events()

        assert queued_ids() == [row.pk]
        assert "queued 1 events, gave up on 0" in caplog.text

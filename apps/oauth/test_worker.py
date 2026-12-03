import importlib
from datetime import timedelta

import pytest
from django.apps import apps as django_apps
from django.utils import timezone
from django_q.models import Schedule
from oauth2_provider.models import Application

from apps.oauth import worker
from apps.oauth.factories import ApplicationFactory

# A module name starting with a digit cannot be imported with `import`.
schedule_migration = importlib.import_module("apps.oauth.migrations.0001_schedule_daily_sweep")


@pytest.mark.integration
@pytest.mark.django_db
class TestDailySweep:
    def test_is_scheduled_once_a_day_and_only_once(self) -> None:
        # Calls oauth 0001's function directly: a transactional test elsewhere
        # flushes the rows migrations wrote into the reused test database.
        Schedule.objects.filter(name=schedule_migration.NAME).delete()

        schedule_migration.add_schedule(django_apps, None)
        schedule_migration.add_schedule(django_apps, None)

        [schedule] = Schedule.objects.filter(name="oauth-daily-sweep")
        assert (schedule.func, schedule.schedule_type, schedule.repeats) == (
            "apps.oauth.worker.sweep",
            Schedule.DAILY,
            -1,
        )

    def test_reversing_the_migration_removes_it(self) -> None:
        schedule_migration.add_schedule(django_apps, None)

        schedule_migration.remove_schedule(django_apps, None)

        assert not Schedule.objects.filter(name="oauth-daily-sweep").exists()

    def test_the_job_runs_the_sweep(self) -> None:
        app = ApplicationFactory.create(registration_source=Application.RegistrationSource.DCR)
        Application.objects.filter(pk=app.pk).update(created=timezone.now() - timedelta(days=8))

        worker.sweep()

        assert Application.objects.count() == 0

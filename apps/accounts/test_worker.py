import importlib
import logging
from datetime import timedelta

import pytest
from django.apps import apps as django_apps
from django.core import mail
from django_q.models import Schedule

from apps.accounts import worker
from apps.accounts._reset_helpers import a_request, a_user, age
from apps.accounts.domain.reset import KEEP_FOR
from apps.accounts.models import PasswordResetEmail

# A module name starting with a digit cannot be imported with `import`.
schedule_migration = importlib.import_module("apps.accounts.migrations.0003_schedule_daily_purge")


@pytest.mark.integration
@pytest.mark.django_db
class TestSendResetEmail:
    def test_replay_of_the_job_sends_once(self) -> None:
        a_user()
        row = a_request()

        worker.send_reset_email(row.pk)
        worker.send_reset_email(row.pk)

        assert [m.to for m in mail.outbox] == [["ana@example.com"]]

    def test_discards_a_job_whose_row_is_gone(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="apps.accounts.worker"):
            worker.send_reset_email(424242)

        assert "row 424242 not found; job discarded" in caplog.text
        assert mail.outbox == []


@pytest.mark.integration
@pytest.mark.django_db
class TestDailyPurge:
    def test_is_scheduled_once_a_day_and_only_once(self) -> None:
        # Calls the migration's function directly: a transactional test
        # elsewhere flushes the rows migrations wrote into the reused test
        # database.
        Schedule.objects.filter(name=schedule_migration.NAME).delete()

        schedule_migration.add_schedule(django_apps, None)
        schedule_migration.add_schedule(django_apps, None)

        [schedule] = Schedule.objects.filter(name="accounts-daily-purge")
        assert (schedule.func, schedule.schedule_type, schedule.repeats) == (
            "apps.accounts.worker.purge_reset_emails",
            Schedule.DAILY,
            -1,
        )

    def test_reversing_the_migration_removes_it(self) -> None:
        schedule_migration.add_schedule(django_apps, None)

        schedule_migration.remove_schedule(django_apps, None)

        assert not Schedule.objects.filter(name="accounts-daily-purge").exists()

    def test_the_job_purges_old_rows(self, caplog: pytest.LogCaptureFixture) -> None:
        age(a_request().pk, by=KEEP_FOR + timedelta(seconds=1))

        with caplog.at_level(logging.INFO, logger="apps.accounts.worker"):
            worker.purge_reset_emails()

        assert PasswordResetEmail.objects.count() == 0
        assert "deleted 1 password reset rows" in caplog.text

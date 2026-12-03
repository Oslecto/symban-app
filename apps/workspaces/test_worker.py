import importlib
import logging
from typing import Any

import pytest
from django.apps import apps as django_apps
from django.core import mail
from django_q.models import Schedule

from apps.workspaces import worker
from apps.workspaces._invitations_helpers import an_invitation, reload
from apps.workspaces._signup_helpers import (
    a_pending_signup,
    all_signups,
    expire,
    open_signup_settings,
)
from apps.workspaces.factories import MembershipFactory

# A module name starting with a digit cannot be imported with `import`.
schedule_migration = importlib.import_module(
    "apps.workspaces.migrations.0007_schedule_signup_purge"
)


@pytest.mark.integration
@pytest.mark.django_db
class TestSendInvitationEmail:
    @pytest.fixture(autouse=True)
    def _invitations_on(self, settings: Any) -> None:
        settings.INVITATIONS_ENABLED = True

    def test_idempotent_job_sends_one_email(self) -> None:
        owner = MembershipFactory.create(role="owner")
        invitation = an_invitation(owner.workspace_id, owner.user_id)

        worker.send_invitation_email(invitation.pk)
        worker.send_invitation_email(invitation.pk)

        assert [m.to for m in mail.outbox] == [["ana@example.com"]]

    def test_discards_a_job_whose_invitation_is_gone(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="apps.workspaces.worker"):
            worker.send_invitation_email(424242)

        assert "invitation 424242 not found; job discarded" in caplog.text
        assert mail.outbox == []

    def test_logs_no_email_address_or_link(self, caplog: pytest.LogCaptureFixture) -> None:
        owner = MembershipFactory.create(role="owner")
        invitation = an_invitation(owner.workspace_id, owner.user_id)

        with caplog.at_level(logging.DEBUG):
            worker.send_invitation_email(invitation.pk)

        assert len(mail.outbox) == 1
        assert "ana@example.com" not in caplog.text
        assert "/invite/" not in caplog.text

    def test_discards_a_queued_job_when_invitations_are_off(
        self, settings: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        settings.INVITATIONS_ENABLED = False
        owner = MembershipFactory.create(role="owner")
        invitation = an_invitation(owner.workspace_id, owner.user_id)

        with caplog.at_level(logging.WARNING, logger="apps.workspaces.worker"):
            worker.send_invitation_email(invitation.pk)

        assert mail.outbox == []
        assert reload(invitation).sent_version == 0
        assert (
            f"send_invitation_email: invitations are off; job for invitation {invitation.pk} "
            "discarded."
        ) in caplog.text


@pytest.mark.integration
@pytest.mark.django_db
class TestSendSignupEmail:
    @pytest.fixture(autouse=True)
    def _signup_on(self, settings: Any) -> None:
        open_signup_settings(settings)

    def test_idempotent_job_sends_one_email(self) -> None:
        pending = a_pending_signup(sent=False)

        worker.send_signup_email(pending.pk)
        worker.send_signup_email(pending.pk)

        assert [m.to for m in mail.outbox] == [["ana@example.com"]]

    def test_discards_a_job_whose_row_is_gone(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="apps.workspaces.worker"):
            worker.send_signup_email(424242)

        assert "signup 424242 not found; job discarded" in caplog.text
        assert mail.outbox == []

    def test_discards_a_queued_job_when_signup_is_off(
        self, settings: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        pending = a_pending_signup(sent=False)
        settings.SIGNUP_ENABLED = False

        with caplog.at_level(logging.WARNING, logger="apps.workspaces.worker"):
            worker.send_signup_email(pending.pk)

        assert f"sign-up is off; job for signup {pending.pk} discarded" in caplog.text
        assert mail.outbox == []
        assert all_signups()[0].sent_at is None

    def test_logs_no_email_address_or_link(self, caplog: pytest.LogCaptureFixture) -> None:
        pending = a_pending_signup(sent=False)

        with caplog.at_level(logging.DEBUG):
            worker.send_signup_email(pending.pk)

        assert len(mail.outbox) == 1
        assert "ana@example.com" not in caplog.text
        assert "/signup/" not in caplog.text


@pytest.mark.integration
@pytest.mark.django_db
class TestDailySignupPurge:
    def test_is_scheduled_once_a_day_and_only_once(self) -> None:
        # Calls the migration's function directly: a transactional test
        # elsewhere flushes the rows migrations wrote into the reused test
        # database.
        Schedule.objects.filter(name=schedule_migration.NAME).delete()

        schedule_migration.add_schedule(django_apps, None)
        schedule_migration.add_schedule(django_apps, None)

        [schedule] = Schedule.objects.filter(name="workspaces-daily-signup-purge")
        assert (schedule.func, schedule.schedule_type, schedule.repeats) == (
            "apps.workspaces.worker.purge_pending_signups",
            Schedule.DAILY,
            -1,
        )

    def test_reversing_the_migration_removes_it(self) -> None:
        schedule_migration.add_schedule(django_apps, None)

        schedule_migration.remove_schedule(django_apps, None)

        assert not Schedule.objects.filter(name="workspaces-daily-signup-purge").exists()

    def test_idempotent_the_job_purges_expired_rows(self, caplog: pytest.LogCaptureFixture) -> None:
        expire(a_pending_signup())

        with caplog.at_level(logging.INFO, logger="apps.workspaces.worker"):
            worker.purge_pending_signups()
            worker.purge_pending_signups()

        assert all_signups() == []
        assert "deleted 1 sign-up rows" in caplog.text
        assert "deleted 0 sign-up rows" in caplog.text

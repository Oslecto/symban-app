from datetime import timedelta
from typing import Any

import pytest
from django.core import mail
from django.utils import timezone
from django_q.models import OrmQ
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.lifecycle._owner_helpers import an_owner, workspace_of, write_on_a_card
from apps.lifecycle.domain.timing import MAX_ATTEMPTS, RETRY_AFTER
from apps.lifecycle.gateways import queue_gateway
from apps.lifecycle.models import LifecycleEmail
from apps.lifecycle.usecases import send_lifecycle_email, sweep_lifecycle_emails

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


def queued_ids() -> list[int]:
    """The row ids of the send jobs in django-q's ORM broker."""
    return [
        job.task["args"][0] for job in OrmQ.objects.all() if job.task["func"] == queue_gateway.SEND
    ]


def run_queued_jobs() -> None:
    """What the worker does with the queue, then the queue is empty."""
    for email_id in queued_ids():
        send_lifecycle_email.execute(email_id)
    OrmQ.objects.all().delete()


def rows() -> list[tuple[int, str, str]]:
    return list(LifecycleEmail.objects.order_by("pk").values_list("person_id", "kind", "status"))


@pytest.fixture
def sweep(django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks) -> Any:
    """Run the sweep and its on_commit enqueues. Any: a callable fixture."""

    def run() -> int:
        with django_capture_on_commit_callbacks(execute=True):
            return sweep_lifecycle_emails.execute()

    return run


@pytest.mark.usefixtures("emails_on")
class TestSweep:
    def test_records_and_queues_one_email_per_due_owner(self, sweep: Any) -> None:
        new = an_owner(joined_ago=timedelta(days=2))
        idle = an_owner(joined_ago=timedelta(days=10))
        write_on_a_card(workspace_of(idle), ago=timedelta(days=4))
        an_owner(joined_ago=timedelta(hours=3))

        assert sweep() == 2

        assert rows() == [
            (new.pk, "activation", "pending"),
            (idle.pk, "reactivation", "pending"),
        ]
        assert queued_ids() == [row.pk for row in LifecycleEmail.objects.order_by("pk")]

    def test_idempotent_sweep_twice_one_email_per_person_and_kind(self, sweep: Any) -> None:
        person = an_owner(joined_ago=timedelta(days=2))

        sweep()
        sweep()
        run_queued_jobs()
        sweep()
        run_queued_jobs()

        assert rows() == [(person.pk, "activation", "sent")]
        assert len(mail.outbox) == 1

    def test_queues_again_only_attempts_that_may_be_retried(self, sweep: Any) -> None:
        sweep()
        stale = an_owner(joined_ago=timedelta(days=2))
        running = an_owner(joined_ago=timedelta(days=2))
        spent = an_owner(joined_ago=timedelta(days=2))
        sweep()
        OrmQ.objects.all().delete()
        long_ago = timezone.now() - RETRY_AFTER - timedelta(minutes=1)
        LifecycleEmail.objects.filter(person=stale).update(attempts=1, claimed_at=long_ago)
        LifecycleEmail.objects.filter(person=running).update(attempts=1, claimed_at=timezone.now())
        LifecycleEmail.objects.filter(person=spent).update(
            attempts=MAX_ATTEMPTS, claimed_at=long_ago
        )

        assert sweep() == 1

        assert queued_ids() == [LifecycleEmail.objects.get(person=stale).pk]

    def test_records_and_queues_nothing_while_the_emails_are_off(
        self, sweep: Any, settings: Any
    ) -> None:
        an_owner(joined_ago=timedelta(days=2))
        sweep()
        OrmQ.objects.all().delete()
        an_owner(joined_ago=timedelta(days=2))
        settings.LIFECYCLE_EMAILS_ENABLED = False

        assert sweep() == 0

        assert (len(rows()), queued_ids()) == (1, [])

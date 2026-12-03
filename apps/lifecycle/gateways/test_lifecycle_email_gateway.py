from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone

from apps.lifecycle._owner_helpers import an_owner, workspace_of
from apps.lifecycle.domain.emails import DueEmail, EmailKind, EmailStatus
from apps.lifecycle.domain.exceptions import LifecycleEmailNotFound
from apps.lifecycle.gateways import lifecycle_email_gateway as gateway
from apps.lifecycle.models import LifecycleEmail
from apps.workspaces.factories import WorkspaceFactory

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

HOUR = timedelta(hours=1)


def a_pending_email(kind: EmailKind = EmailKind.ACTIVATION, **fields: Any) -> LifecycleEmail:
    """Any: values of LifecycleEmail fields to set after the insert."""
    person = an_owner()
    gateway.record([DueEmail(person.pk, workspace_of(person).pk, kind)])
    email = LifecycleEmail.objects.get(person=person, kind=kind)
    if fields:
        LifecycleEmail.objects.filter(pk=email.pk).update(**fields)
        email.refresh_from_db()
    return email


def test_record_keeps_one_row_per_person_and_kind() -> None:
    person = an_owner()
    due = DueEmail(person.pk, workspace_of(person).pk, EmailKind.ACTIVATION)
    gateway.record([due])
    LifecycleEmail.objects.filter(person=person).update(status=EmailStatus.SENT)

    gateway.record([due, DueEmail(person.pk, due.workspace_id, EmailKind.REACTIVATION)])

    rows = LifecycleEmail.objects.filter(person=person).order_by("kind")
    assert [(r.kind, r.status, r.attempts) for r in rows] == [
        ("activation", "sent", 0),
        ("reactivation", "pending", 0),
    ]


def test_record_keeps_one_email_per_person_and_kind_across_workspaces() -> None:
    # Review 14614: an owner listed under two workspaces still gets each
    # email once. Today a person has one Membership (OneToOne), so this is
    # the unique (person, kind) holding should that ever change.
    person = an_owner()
    other = WorkspaceFactory.create()
    first = DueEmail(person.pk, workspace_of(person).pk, EmailKind.ACTIVATION)

    gateway.record([first, DueEmail(person.pk, other.pk, EmailKind.ACTIVATION)])
    gateway.record([DueEmail(person.pk, other.pk, EmailKind.ACTIVATION)])

    rows = LifecycleEmail.objects.filter(person=person)
    assert [(r.kind, r.workspace_id) for r in rows] == [("activation", first.workspace_id)]


def test_retryable_ids_are_pending_with_attempts_left_and_not_claimed_lately() -> None:
    now = timezone.now()
    fresh = a_pending_email()
    stale = a_pending_email(attempts=1, claimed_at=now - 2 * HOUR)
    a_pending_email(attempts=1, claimed_at=now - HOUR / 2)
    a_pending_email(attempts=3, claimed_at=now - 2 * HOUR)
    a_pending_email(status=EmailStatus.SENT)

    found = gateway.retryable_ids(stale_before=now - HOUR, max_attempts=3)

    assert found == [fresh.pk, stale.pk]


def test_get_raises_for_a_row_that_is_gone() -> None:
    with pytest.raises(LifecycleEmailNotFound):
        gateway.get(0)


def test_claim_takes_one_attempt_once() -> None:
    email = a_pending_email()
    now = timezone.now()

    first = gateway.claim(email.pk, attempts=0, now=now, stale_before=now - HOUR, max_attempts=3)
    second = gateway.claim(email.pk, attempts=0, now=now, stale_before=now - HOUR, max_attempts=3)

    email.refresh_from_db()
    assert (first, second) == (True, False)
    assert (email.attempts, email.claimed_at) == (1, now)


def test_claim_refuses_an_attempt_still_running() -> None:
    now = timezone.now()
    email = a_pending_email(attempts=1, claimed_at=now - HOUR / 2)

    claimed = gateway.claim(email.pk, attempts=1, now=now, stale_before=now - HOUR, max_attempts=3)

    assert claimed is False


def test_mark_sent_closes_a_pending_email() -> None:
    email = a_pending_email(last_error="EmailNotSent")
    now = timezone.now()

    gateway.mark_sent(email.pk, now)

    email.refresh_from_db()
    assert (email.status, email.sent_at, email.last_error) == ("sent", now, "")


def test_mark_skipped_only_from_pending() -> None:
    pending = a_pending_email()
    sent = a_pending_email(status=EmailStatus.SENT)

    assert (gateway.mark_skipped(pending.pk), gateway.mark_skipped(sent.pk)) == (True, False)
    pending.refresh_from_db()
    assert pending.status == "skipped"


def test_record_failure_keeps_a_retryable_email_pending() -> None:
    email = a_pending_email()

    gateway.record_failure(email.pk, "EmailNotSent", final=False)

    email.refresh_from_db()
    assert (email.status, email.last_error) == ("pending", "EmailNotSent")


def test_record_failure_closes_a_final_one() -> None:
    email = a_pending_email()

    gateway.record_failure(email.pk, "EmailRejected", final=True)

    email.refresh_from_db()
    assert (email.status, email.last_error) == ("failed", "EmailRejected")

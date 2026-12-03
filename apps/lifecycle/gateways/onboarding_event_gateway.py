"""The onboarding events outbox (K326.5): one row per person and event,
written in the transaction of the change it announces, sent by the
worker. The row keeps no email nor body: the payload is read when it is
sent."""

from collections.abc import Iterable
from datetime import datetime

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django_q.tasks import async_task

from apps.lifecycle.domain.onboarding import (
    MAX_ERROR_LENGTH,
    OnboardingKind,
    OnboardingPayload,
    OnboardingStatus,
    is_events_url,
)
from apps.lifecycle.models import OnboardingEvent

SEND = "apps.lifecycle.worker.send_onboarding_event"


def is_configured() -> bool:
    """The URL (https, or http to localhost) and the secret: without them
    nothing is recorded, so turning the emitter on later does not send a
    flood of old events."""
    url = settings.ONBOARDING_EVENTS_URL
    return bool(url and settings.ONBOARDING_EVENTS_SECRET and is_events_url(url))


def internal_user_ids() -> frozenset[int]:
    return frozenset(settings.INTERNAL_USER_IDS)


def record(
    person_id: int, workspace_id: int, kind: OnboardingKind, method: str, at: datetime
) -> bool:
    """Insert the row, unique per (person, kind), and queue its job on
    commit (`robust`: a queue that fails must not fail the sign-up; the
    sweep takes the pending row). False when the row already exists: no
    second row, no second job. The savepoint keeps the caller's
    transaction usable."""
    try:
        with transaction.atomic():
            row = OnboardingEvent.objects.create(
                person_id=person_id,
                workspace_id=workspace_id,
                kind=kind.value,
                method=method,
                occurred_at=at,
            )
    except IntegrityError:
        return False
    transaction.on_commit(lambda: queue_send(row.pk), robust=True)
    return True


def signed_up_in(workspace_id: int) -> list[tuple[int, str]]:
    """(person id, method) of each `signup` event recorded in the
    workspace, oldest first: the people its milestones are announced to."""
    return list(
        OnboardingEvent.objects.filter(workspace_id=workspace_id, kind=OnboardingKind.SIGNUP.value)
        .order_by("pk")
        .values_list("person_id", "method")
    )


def queue_send(row_id: int) -> None:
    async_task(SEND, row_id)


def claim(row_id: int, at: datetime) -> OnboardingPayload | None:
    """Compare-and-set pending -> sending (attempts + 1, claimed_at): the
    one run that takes it gets its payload; None for a row gone, sent,
    failed or being sent by another run."""
    taken = OnboardingEvent.objects.filter(pk=row_id, status=OnboardingStatus.PENDING.value).update(
        status=OnboardingStatus.SENDING.value, claimed_at=at, attempts=F("attempts") + 1
    )
    if taken != 1:
        return None
    row = OnboardingEvent.objects.select_related("person", "workspace").get(pk=row_id)
    return OnboardingPayload(
        kind=OnboardingKind(row.kind),
        user_id=row.person_id,
        workspace_id=row.workspace_id,
        workspace_name=row.workspace.name,
        email=row.person.email,
        method=row.method,
        at=row.occurred_at,
    )


def finish(row_id: int, status: OnboardingStatus, error: str, at: datetime) -> None:
    """From sending to `status`; sent_at only when sent."""
    OnboardingEvent.objects.filter(pk=row_id, status=OnboardingStatus.SENDING.value).update(
        status=status.value,
        last_error=error[:MAX_ERROR_LENGTH],
        sent_at=at if status is OnboardingStatus.SENT else None,
    )


def unsent(stuck_before: datetime) -> list[OnboardingEvent]:
    """Rows to try again: pending, or sending since before `stuck_before`
    (their worker died mid-send)."""
    return list(OnboardingEvent.objects.filter(_unsent(stuck_before)).order_by("pk"))


def _unsent(stuck_before: datetime) -> Q:
    return Q(status=OnboardingStatus.PENDING.value) | Q(
        status=OnboardingStatus.SENDING.value, claimed_at__lt=stuck_before
    )


def release(row_ids: Iterable[int], stuck_before: datetime) -> None:
    """A stuck `sending` row back to pending, so its job can claim it."""
    OnboardingEvent.objects.filter(
        pk__in=list(row_ids),
        status=OnboardingStatus.SENDING.value,
        claimed_at__lt=stuck_before,
    ).update(status=OnboardingStatus.PENDING.value)


def give_up(row_ids: Iterable[int], stuck_before: datetime) -> None:
    """Mark failed the rows still as unsent() read them: pending, or stuck
    sending. A row a job claimed since (sending after `stuck_before`) is
    that job's to finish."""
    OnboardingEvent.objects.filter(_unsent(stuck_before), pk__in=list(row_ids)).update(
        status=OnboardingStatus.FAILED.value
    )

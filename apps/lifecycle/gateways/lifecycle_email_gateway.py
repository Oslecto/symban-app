"""The LifecycleEmail rows (K322): one per person and kind, written before
the email is sent, then claimed and closed by compare-and-set so a replay
or a second worker never sends it twice (CLAUDE.md, "Idempotency")."""

from collections.abc import Iterable
from datetime import datetime

from django.db.models import F, Q

from apps.lifecycle.domain.emails import DueEmail, EmailStatus
from apps.lifecycle.domain.exceptions import LifecycleEmailNotFound
from apps.lifecycle.models import LifecycleEmail


def record(due: Iterable[DueEmail]) -> None:
    """A pending row for each email due. One that already has its row
    (pending, sent, skipped or failed) keeps it: the unique (person, kind)
    turns the insert into nothing."""
    LifecycleEmail.objects.bulk_create(
        [
            LifecycleEmail(person_id=d.person_id, workspace_id=d.workspace_id, kind=d.kind)
            for d in due
        ],
        ignore_conflicts=True,
    )


def _claimable(stale_before: datetime, max_attempts: int) -> Q:
    """Pending, attempts left, and never claimed or claimed before
    `stale_before` (an attempt that is not still running)."""
    return Q(status=EmailStatus.PENDING, attempts__lt=max_attempts) & (
        Q(claimed_at__isnull=True) | Q(claimed_at__lt=stale_before)
    )


def retryable_ids(*, stale_before: datetime, max_attempts: int) -> list[int]:
    return list(
        LifecycleEmail.objects.filter(_claimable(stale_before, max_attempts))
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def get(email_id: int) -> LifecycleEmail:
    """The row with its person (the address). Raises LifecycleEmailNotFound."""
    try:
        return LifecycleEmail.objects.select_related("person").get(pk=email_id)
    except LifecycleEmail.DoesNotExist as exc:
        raise LifecycleEmailNotFound(email_id) from exc


def claim(
    email_id: int, *, attempts: int, now: datetime, stale_before: datetime, max_attempts: int
) -> bool:
    """Take one attempt: True for the one run whose UPDATE matched (still
    claimable, and `attempts` as it read them), False for any other."""
    return bool(
        LifecycleEmail.objects.filter(_claimable(stale_before, max_attempts))
        .filter(pk=email_id, attempts=attempts)
        .update(attempts=F("attempts") + 1, claimed_at=now)
    )


def mark_sent(email_id: int, now: datetime) -> None:
    LifecycleEmail.objects.filter(pk=email_id, status=EmailStatus.PENDING).update(
        status=EmailStatus.SENT, sent_at=now, last_error=""
    )


def mark_skipped(email_id: int) -> bool:
    """Pending → skipped; False when it was no longer pending."""
    return bool(
        LifecycleEmail.objects.filter(pk=email_id, status=EmailStatus.PENDING).update(
            status=EmailStatus.SKIPPED
        )
    )


def record_failure(email_id: int, error: str, *, final: bool) -> None:
    """Keep the failure on the row: `failed` when no attempt is left (or a
    retry would fail the same way), still pending otherwise."""
    changes: dict[str, str] = {"last_error": error[:64]}
    if final:
        changes["status"] = EmailStatus.FAILED
    LifecycleEmail.objects.filter(pk=email_id, status=EmailStatus.PENDING).update(**changes)

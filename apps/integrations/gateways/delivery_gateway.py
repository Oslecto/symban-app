"""IntegrationDelivery rows (K134.3): the dedupe record and the delivery log."""

from datetime import datetime
from typing import TYPE_CHECKING

from django.db import IntegrityError, transaction
from django.db.models import F, Window
from django.db.models.functions import RowNumber
from django.utils import timezone

from apps.integrations.domain.deliveries import DeliveryStatus, Extracted
from apps.integrations.domain.grouping import DeliveryEffect
from apps.integrations.models import IntegrationDelivery

if TYPE_CHECKING:
    from django.db.models import QuerySet

# The dedupe key (IntegrationDelivery.Meta): its violation is a redelivery;
# any other integrity error is a bug and propagates.
_KEY_CONSTRAINT = "unique_integration_delivery_key"


def insert_received(
    integration_id: int, key: str, extracted: Extracted
) -> IntegrationDelivery | None:
    """Record an accepted delivery, or None when its key is already there
    (a redelivery). The savepoint keeps the outer transaction usable."""
    try:
        with transaction.atomic():
            return IntegrationDelivery.objects.create(
                integration_id=integration_id,
                key=key,
                status=DeliveryStatus.RECEIVED.value,
                extracted=extracted.to_json(),
            )
    except IntegrityError as exc:
        if _KEY_CONSTRAINT not in str(exc):
            raise
        return None


def has_key(integration_id: int, key: str) -> bool:
    """Whether a delivery with `key` was already accepted (a replay)."""
    return IntegrationDelivery.objects.filter(integration_id=integration_id, key=key).exists()


def count_replay(integration_id: int, key: str) -> None:
    IntegrationDelivery.objects.filter(integration_id=integration_id, key=key).update(
        replays=F("replays") + 1
    )


def record_rejected(integration_id: int, reason: str, extracted: Extracted | None = None) -> None:
    """A refusal, with our reason. `extracted` only for an email (K136):
    its sender and subject, so the log can offer "Allow sender"."""
    IntegrationDelivery.objects.create(
        integration_id=integration_id,
        status=DeliveryStatus.REJECTED.value,
        reason=reason,
        extracted={} if extracted is None else extracted.to_json(),
    )


def count_since(integration_id: int, since: datetime, *, limit: int, rejected: bool) -> int:
    """How many rejected deliveries (`rejected`), or accepted ones (any
    other status), arrived from `since`, counting at most `limit` rows: a
    cap only needs to know it is reached."""
    in_window = IntegrationDelivery.objects.filter(
        integration_id=integration_id, created_at__gte=since
    )
    if rejected:
        in_window = in_window.filter(status=DeliveryStatus.REJECTED.value)
    else:
        in_window = in_window.exclude(status=DeliveryStatus.REJECTED.value)
    recent = in_window.values("pk")[:limit]
    return IntegrationDelivery.objects.filter(pk__in=recent).count()


def find(delivery_id: int) -> IntegrationDelivery | None:
    return IntegrationDelivery.objects.filter(pk=delivery_id).first()


def claim(delivery_id: int) -> bool:
    """Compare-and-set received → applied: False when another run took it
    (CLAUDE.md, "Idempotency"). finish() then records the outcome, in the
    same transaction."""
    return bool(
        IntegrationDelivery.objects.filter(
            pk=delivery_id, status=DeliveryStatus.RECEIVED.value
        ).update(status=DeliveryStatus.APPLIED.value)
    )


# An email's delivery waits for the worker while received, or failed with
# its email id still kept: Resend could not be reached and a later run reads
# the email again (K136.2).
_EMAIL_PENDING = (DeliveryStatus.RECEIVED.value, DeliveryStatus.FAILED.value)


def _pending_email(delivery_id: int) -> "QuerySet[IntegrationDelivery]":
    return IntegrationDelivery.objects.filter(
        pk=delivery_id, status__in=_EMAIL_PENDING, extracted__has_key="email_id"
    )


def is_pending_email(delivery_id: int) -> bool:
    return _pending_email(delivery_id).exists()


def claim_email(delivery_id: int) -> bool:
    """Compare-and-set pending → applied (claim, for an email): False when
    another run took it or it was settled."""
    return bool(_pending_email(delivery_id).update(status=DeliveryStatus.APPLIED.value))


def fail_retryable(delivery_id: int, reason: str) -> None:
    """Resend could not be reached: failed, keeping the email id, so a
    later run reads it again."""
    _pending_email(delivery_id).update(status=DeliveryStatus.FAILED.value, reason=reason)


def reject_pending(delivery_id: int, reason: str) -> None:
    """The worker refused the email (its sender): rejected, which drops
    the key (a refusal is no dedupe record) and keeps the sender and the
    subject for the log, as a refusal at the door does."""
    _pending_email(delivery_id).update(
        status=DeliveryStatus.REJECTED.value,
        key="",
        reason=reason,
        applied_at=timezone.now(),
    )


def finish(
    delivery_id: int,
    *,
    status: DeliveryStatus,
    effect: DeliveryEffect | None,
    task_id: int | None,
    reason: str,
) -> None:
    """The outcome, and the extracted fields dropped (ADR-002, item 4)."""
    IntegrationDelivery.objects.filter(pk=delivery_id).update(
        status=status.value,
        effect="" if effect is None else effect.value,
        task_id=task_id,
        reason=reason,
        extracted={},
        applied_at=timezone.now(),
    )


def find_rejected(integration_id: int, delivery_id: int) -> IntegrationDelivery | None:
    """One of the integration's refused deliveries; None for another
    integration's, one that was taken, or one swept away."""
    return IntegrationDelivery.objects.filter(
        pk=delivery_id, integration_id=integration_id, status=DeliveryStatus.REJECTED.value
    ).first()


def list_recent(integration_id: int, *, limit: int) -> list[IntegrationDelivery]:
    """Newest first, each with its task."""
    return list(
        IntegrationDelivery.objects.select_related("task").filter(integration_id=integration_id)[
            :limit
        ]
    )


def delete_created_before(cutoff: datetime) -> int:
    deleted, _ = IntegrationDelivery.objects.filter(created_at__lt=cutoff).delete()
    return deleted


def delete_rejected_beyond(keep: int, *, batch_size: int = 1000) -> int:
    """Delete each integration's rejected deliveries past its `keep` newest,
    `batch_size` rows at a time: a flood of bad signatures cannot grow the
    log without end. The ranking runs in SQL; only ids reach Python."""
    deleted = 0
    while True:
        beyond = list(
            IntegrationDelivery.objects.filter(status=DeliveryStatus.REJECTED.value)
            .annotate(
                rank=Window(
                    RowNumber(),
                    partition_by=[F("integration_id")],
                    order_by=[F("created_at").desc(), F("id").desc()],
                )
            )
            .filter(rank__gt=keep)
            .values_list("pk", flat=True)[:batch_size]
        )
        if not beyond:
            return deleted
        count, _ = IntegrationDelivery.objects.filter(pk__in=beyond).delete()
        deleted += count

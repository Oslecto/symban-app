from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.integrations.domain.deliveries import DeliveryStatus, Extracted
from apps.integrations.domain.grouping import DeliveryEffect
from apps.integrations.factories import IntegrationDeliveryFactory, IntegrationFactory
from apps.integrations.gateways import delivery_gateway
from apps.integrations.models import IntegrationDelivery
from apps.tasks.factories import TaskFactory

EXTRACTED = Extracted(title="Disk full", description="On db-1", group="db-1")


@pytest.mark.integration
@pytest.mark.django_db
class TestInsertReceived:
    def test_stores_the_key_and_what_was_extracted(self) -> None:
        integration = IntegrationFactory.create()

        delivery = delivery_gateway.insert_received(integration.pk, "req-1", EXTRACTED)

        assert delivery is not None
        row = IntegrationDelivery.objects.get(pk=delivery.pk)
        assert (row.integration_id, row.key, row.status, row.extracted, row.replays) == (
            integration.pk,
            "req-1",
            "received",
            EXTRACTED.to_json(),
            0,
        )

    def test_a_key_already_taken_is_none_and_the_transaction_stays_usable(self) -> None:
        integration = IntegrationFactory.create()
        delivery_gateway.insert_received(integration.pk, "req-1", EXTRACTED)

        assert delivery_gateway.insert_received(integration.pk, "req-1", EXTRACTED) is None
        assert IntegrationDelivery.objects.filter(integration=integration).count() == 1

    def test_the_same_key_on_another_integration_is_another_delivery(self) -> None:
        delivery_gateway.insert_received(IntegrationFactory.create().pk, "req-1", EXTRACTED)

        other = IntegrationFactory.create()

        assert delivery_gateway.insert_received(other.pk, "req-1", EXTRACTED) is not None


@pytest.mark.integration
@pytest.mark.django_db
class TestHasKey:
    def test_only_this_integrations_key(self) -> None:
        delivery = IntegrationDeliveryFactory.create(key="sha256:abc")
        other = IntegrationFactory.create()

        assert delivery_gateway.has_key(delivery.integration_id, "sha256:abc") is True
        assert delivery_gateway.has_key(delivery.integration_id, "sha256:abd") is False
        assert delivery_gateway.has_key(other.pk, "sha256:abc") is False


@pytest.mark.integration
@pytest.mark.django_db
class TestReplaysAndRejections:
    def test_count_replay_adds_one_to_that_delivery(self) -> None:
        row = IntegrationDeliveryFactory.create(key="req-1")
        IntegrationDeliveryFactory.create(integration=row.integration, key="req-2")

        delivery_gateway.count_replay(row.integration_id, "req-1")
        delivery_gateway.count_replay(row.integration_id, "req-1")

        replays = dict(IntegrationDelivery.objects.values_list("key", "replays"))
        assert replays == {"req-1": 2, "req-2": 0}

    def test_record_rejected_keeps_only_our_reason(self) -> None:
        integration = IntegrationFactory.create()

        delivery_gateway.record_rejected(integration.pk, "Signature does not match.")

        row = IntegrationDelivery.objects.get(integration=integration)
        assert (row.status, row.key, row.reason, row.extracted) == (
            "rejected",
            "",
            "Signature does not match.",
            {},
        )

    def test_record_rejected_may_keep_an_emails_sender_and_subject(self) -> None:
        integration = IntegrationFactory.create()
        extracted = Extracted("Disk full", "", "", sender="ana@example.com", email_id="e-1")

        delivery_gateway.record_rejected(integration.pk, "Sender not allowed.", extracted)

        row = IntegrationDelivery.objects.get(integration=integration)
        assert (row.status, row.reason, row.extracted) == (
            "rejected",
            "Sender not allowed.",
            extracted.to_json(),
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestCountSince:
    def test_counts_accepted_and_rejected_deliveries_apart(self) -> None:
        integration = IntegrationFactory.create()
        now = timezone.now()
        IntegrationDeliveryFactory.create(integration=integration, status="applied")
        IntegrationDeliveryFactory.create_batch(
            2, integration=integration, status="rejected", key="", created_at=now
        )
        since = now - timedelta(minutes=1)

        accepted = delivery_gateway.count_since(integration.pk, since, limit=60, rejected=False)
        rejected = delivery_gateway.count_since(integration.pk, since, limit=60, rejected=True)

        assert (accepted, rejected) == (1, 2)

    def test_counts_this_integrations_deliveries_from_the_cutoff(self) -> None:
        integration = IntegrationFactory.create()
        now = timezone.now()
        IntegrationDeliveryFactory.create(integration=integration, created_at=now)
        IntegrationDeliveryFactory.create(integration=integration, status="applied", created_at=now)
        IntegrationDeliveryFactory.create(
            integration=integration, created_at=now - timedelta(minutes=2)
        )
        IntegrationDeliveryFactory.create(created_at=now)

        since = now - timedelta(minutes=1)

        assert delivery_gateway.count_since(integration.pk, since, limit=60, rejected=False) == 2

    def test_stops_counting_at_the_limit(self) -> None:
        integration = IntegrationFactory.create()
        IntegrationDeliveryFactory.create_batch(3, integration=integration)

        since = timezone.now() - timedelta(minutes=1)

        assert delivery_gateway.count_since(integration.pk, since, limit=2, rejected=False) == 2


@pytest.mark.integration
@pytest.mark.django_db
class TestClaimAndFinish:
    def test_claim_takes_a_received_delivery_once(self) -> None:
        row = IntegrationDeliveryFactory.create()

        assert delivery_gateway.claim(row.pk) is True
        assert delivery_gateway.claim(row.pk) is False
        assert IntegrationDelivery.objects.get(pk=row.pk).status == "applied"

    def test_finish_records_the_outcome_and_drops_the_extracted_fields(self) -> None:
        row = IntegrationDeliveryFactory.create()
        task = TaskFactory.create()
        delivery_gateway.claim(row.pk)

        delivery_gateway.finish(
            row.pk,
            status=DeliveryStatus.APPLIED,
            effect=DeliveryEffect.CREATED,
            task_id=task.pk,
            reason="",
        )

        found = IntegrationDelivery.objects.get(pk=row.pk)
        assert (found.status, found.effect, found.task_id, found.extracted) == (
            "applied",
            "created",
            task.pk,
            {},
        )
        assert found.applied_at is not None

    def test_finish_records_a_failure_with_no_effect(self) -> None:
        row = IntegrationDeliveryFactory.create()

        delivery_gateway.finish(
            row.pk, status=DeliveryStatus.FAILED, effect=None, task_id=None, reason="Nope."
        )

        found = IntegrationDelivery.objects.get(pk=row.pk)
        assert (found.status, found.effect, found.reason, found.extracted) == (
            "failed",
            "",
            "Nope.",
            {},
        )

    def test_find_is_none_for_a_missing_delivery(self) -> None:
        row = IntegrationDeliveryFactory.create()

        assert delivery_gateway.find(row.pk) == row
        assert delivery_gateway.find(row.pk + 1000) is None


@pytest.mark.integration
@pytest.mark.django_db
class TestListRecent:
    def test_newest_first_with_their_tasks_up_to_the_limit(self) -> None:
        integration = IntegrationFactory.create()
        now = timezone.now()
        old = IntegrationDeliveryFactory.create(
            integration=integration, created_at=now - timedelta(hours=1)
        )
        new = IntegrationDeliveryFactory.create(
            integration=integration, created_at=now, task=TaskFactory.create()
        )
        IntegrationDeliveryFactory.create(created_at=now)

        assert delivery_gateway.list_recent(integration.pk, limit=5) == [new, old]
        assert delivery_gateway.list_recent(integration.pk, limit=1) == [new]


@pytest.mark.integration
@pytest.mark.django_db
class TestSweep:
    def test_deletes_deliveries_created_before_the_cutoff(self) -> None:
        now = timezone.now()
        old = IntegrationDeliveryFactory.create(created_at=now - timedelta(days=8))
        kept = IntegrationDeliveryFactory.create(created_at=now - timedelta(days=6))

        deleted = delivery_gateway.delete_created_before(now - timedelta(days=7))

        assert deleted == 1
        assert list(IntegrationDelivery.objects.values_list("pk", flat=True)) == [kept.pk]
        assert not IntegrationDelivery.objects.filter(pk=old.pk).exists()

    def test_keeps_only_the_newest_rejected_of_each_integration(self) -> None:
        first, second = IntegrationFactory.create(), IntegrationFactory.create()
        now = timezone.now()
        rejected = [
            IntegrationDeliveryFactory.create(
                integration=first, status="rejected", key="", created_at=now - timedelta(seconds=n)
            )
            for n in range(3)
        ]
        accepted = IntegrationDeliveryFactory.create(
            integration=first, created_at=now - timedelta(days=1)
        )
        other = IntegrationDeliveryFactory.create(
            integration=second, status="rejected", key="", created_at=now - timedelta(days=1)
        )

        with CaptureQueriesContext(connection) as queries:
            deleted = delivery_gateway.delete_rejected_beyond(2, batch_size=1)

        assert deleted == 1
        assert set(IntegrationDelivery.objects.values_list("pk", flat=True)) == {
            rejected[0].pk,
            rejected[1].pk,
            accepted.pk,
            other.pk,
        }
        # Ranked in SQL: no query reads the rejected rows' columns.
        assert not any('"reason"' in query["sql"] for query in queries.captured_queries)


@pytest.mark.integration
@pytest.mark.django_db
def test_delete_rejected_beyond_works_through_more_than_one_batch() -> None:
    integration = IntegrationFactory.create()
    now = timezone.now()
    for n in range(7):
        IntegrationDeliveryFactory.create(
            integration=integration,
            status="rejected",
            key="",
            created_at=now - timedelta(seconds=n),
        )

    deleted = delivery_gateway.delete_rejected_beyond(2, batch_size=2)

    assert deleted == 5
    assert IntegrationDelivery.objects.count() == 2


def _email_delivery(**fields: object) -> IntegrationDelivery:
    extracted = Extracted("Disk full", "", "", sender="ana@example.com", email_id="em-1")
    return IntegrationDeliveryFactory.create(extracted=extracted.to_json(), **fields)


def _state(delivery: IntegrationDelivery) -> tuple[str, str, str, dict[str, str]]:
    row = IntegrationDelivery.objects.get(pk=delivery.pk)
    return row.status, row.key, row.reason, row.extracted


@pytest.mark.integration
@pytest.mark.django_db
class TestEmailDeliveries:
    def test_an_email_is_pending_while_received_or_failed_with_its_email_id(self) -> None:
        received, failed = _email_delivery(), _email_delivery(status="failed")
        webhook = IntegrationDeliveryFactory.create()
        settled = _email_delivery(status="applied")

        assert [
            delivery_gateway.is_pending_email(d.pk) for d in (received, failed, webhook, settled)
        ] == [True, True, False, False]

    def test_claim_email_takes_it_once(self) -> None:
        delivery = _email_delivery(status="failed")

        assert delivery_gateway.claim_email(delivery.pk) is True
        assert delivery_gateway.claim_email(delivery.pk) is False
        assert _state(delivery)[0] == "applied"

    def test_fail_retryable_keeps_the_email_id_and_the_key(self) -> None:
        delivery = _email_delivery(key="m1@x.com")

        delivery_gateway.fail_retryable(delivery.pk, "Resend answered 503.")

        status, key, reason, extracted = _state(delivery)
        assert (status, key, reason, extracted["email_id"]) == (
            "failed",
            "m1@x.com",
            "Resend answered 503.",
            "em-1",
        )
        assert delivery_gateway.is_pending_email(delivery.pk) is True

    def test_reject_pending_drops_the_key_and_keeps_the_sender_for_the_log(self) -> None:
        delivery = _email_delivery(key="m1@x.com")

        delivery_gateway.reject_pending(delivery.pk, "The sender is not allowed.")

        status, key, reason, extracted = _state(delivery)
        assert (status, key, reason, extracted["sender"]) == (
            "rejected",
            "",
            "The sender is not allowed.",
            "ana@example.com",
        )
        assert IntegrationDelivery.objects.get(pk=delivery.pk).applied_at is not None
        assert delivery_gateway.is_pending_email(delivery.pk) is False

    def test_a_settled_email_is_neither_failed_nor_rejected_again(self) -> None:
        delivery = _email_delivery(status="applied")

        delivery_gateway.fail_retryable(delivery.pk, "x")
        delivery_gateway.reject_pending(delivery.pk, "y")

        assert _state(delivery)[:3] == ("applied", delivery.key, "")

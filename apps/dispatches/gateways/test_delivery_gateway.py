from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone

from apps.agents.factories import AgentFactory
from apps.dispatches._dispatch_helpers import agent_with_webhook
from apps.dispatches.gateways import delivery_gateway
from apps.dispatches.models import WebhookDelivery
from apps.tasks.factories import TaskFactory


@pytest.fixture
def delivery(db: None) -> WebhookDelivery:
    agent = agent_with_webhook()
    return delivery_gateway.create(uuid4(), agent.id, None, "test", {"event": "test"})


@pytest.mark.integration
@pytest.mark.django_db
class TestClaimAttempt:
    def test_only_the_first_claim_of_an_attempt_wins(self, delivery: WebhookDelivery) -> None:
        assert delivery_gateway.claim_attempt(delivery.pk, 0) is True
        assert delivery_gateway.claim_attempt(delivery.pk, 0) is False

        delivery.refresh_from_db()
        assert (delivery.status, delivery.attempts) == ("sending", 1)

    def test_a_stale_attempt_count_cannot_claim(self, delivery: WebhookDelivery) -> None:
        delivery_gateway.claim_attempt(delivery.pk, 0)
        delivery_gateway.mark_retry(delivery.pk, 1, 503, "HTTP 503", timezone.now())

        assert delivery_gateway.claim_attempt(delivery.pk, 0) is False
        assert delivery_gateway.claim_attempt(delivery.pk, 1) is True


@pytest.mark.integration
@pytest.mark.django_db
class TestReclaimStale:
    def test_puts_an_attempt_started_before_the_cutoff_back_to_pending(
        self, delivery: WebhookDelivery
    ) -> None:
        delivery_gateway.claim_attempt(delivery.pk, 0)

        assert delivery_gateway.reclaim_stale(delivery.pk, timezone.now() + timedelta(seconds=1))

        delivery.refresh_from_db()
        assert (delivery.status, delivery.attempts) == ("pending", 1)

    def test_leaves_an_attempt_started_after_the_cutoff(self, delivery: WebhookDelivery) -> None:
        delivery_gateway.claim_attempt(delivery.pk, 0)

        assert not delivery_gateway.reclaim_stale(
            delivery.pk, timezone.now() - timedelta(seconds=1)
        )

        delivery.refresh_from_db()
        assert delivery.status == "sending"

    def test_leaves_a_row_that_is_not_sending(self, delivery: WebhookDelivery) -> None:
        assert not delivery_gateway.reclaim_stale(
            delivery.pk, timezone.now() + timedelta(seconds=1)
        )

        delivery.refresh_from_db()
        assert delivery.status == "pending"


@pytest.mark.integration
@pytest.mark.django_db
class TestFinishAttempt:
    def test_a_reclaimed_slow_attempt_cannot_record_over_the_newer_one(
        self, delivery: WebhookDelivery
    ) -> None:
        delivery_gateway.claim_attempt(delivery.pk, 0)
        delivery_gateway.reclaim_stale(delivery.pk, timezone.now() + timedelta(seconds=1))
        delivery_gateway.claim_attempt(delivery.pk, 1)  # attempt 2 is now in flight

        delivery_gateway.mark_failed(delivery.pk, 1, None, "late answer of attempt 1")

        delivery.refresh_from_db()
        assert (delivery.status, delivery.attempts, delivery.last_error) == ("sending", 2, "")

    def test_only_a_sending_row_records_an_outcome(self, delivery: WebhookDelivery) -> None:
        delivery_gateway.mark_failed(delivery.pk, 1, 500, "late")

        delivery.refresh_from_db()
        assert (delivery.status, delivery.last_error) == ("pending", "")

    def test_errors_are_cut_to_the_column_size(self, delivery: WebhookDelivery) -> None:
        delivery_gateway.claim_attempt(delivery.pk, 0)

        delivery_gateway.mark_retry(delivery.pk, 1, None, "x" * 500, timezone.now() + timedelta(1))

        delivery.refresh_from_db()
        assert delivery.last_error == "x" * 200


@pytest.mark.integration
@pytest.mark.django_db
class TestLatestPerAgentOnTask:
    def test_newest_per_agent_of_that_task_by_name_ignoring_case(self) -> None:
        task, other_task = TaskFactory.create(), TaskFactory.create()
        workspace = task.column.board.workspace
        zed = AgentFactory.create(workspace=workspace, name="zed")
        amy = AgentFactory.create(workspace=workspace, name="Amy")
        delivery_gateway.create(uuid4(), zed.id, task.id, "task.assigned", {})
        newest = delivery_gateway.create(uuid4(), zed.id, task.id, "approval.answered", {})
        amys = delivery_gateway.create(uuid4(), amy.id, task.id, "task.assigned", {})
        delivery_gateway.create(uuid4(), amy.id, other_task.id, "task.assigned", {})

        rows = delivery_gateway.latest_per_agent_on_task(task.id)

        assert [row.pk for row in rows] == [amys.pk, newest.pk]

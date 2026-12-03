from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction

from apps.agents.factories import AgentFactory
from apps.dispatches.factories import WorkspaceWebhookFactory
from apps.dispatches.gateways import delivery_gateway, workspace_webhook_gateway
from apps.dispatches.models import WebhookDelivery, WorkspaceWebhook
from apps.tasks.factories import TaskFactory

SECRET = "whsec_" + "g" * 43  # pragma: allowlist secret


@pytest.mark.integration
@pytest.mark.django_db
class TestSave:
    def test_creates_it_off_by_default_then_replaces_it(self) -> None:
        manager = AgentFactory.create()
        other = AgentFactory.create(workspace=manager.workspace)

        workspace_webhook_gateway.save(
            manager.workspace_id, manager.id, "https://a.example/h", SECRET
        )
        workspace_webhook_gateway.save(
            manager.workspace_id, other.id, "https://b.example/h", SECRET, "Bearer x", True
        )

        [row] = WorkspaceWebhook.objects.all()
        assert (row.manager_agent_id, row.url, row.authorization, row.enabled) == (
            other.id,
            "https://b.example/h",
            "Bearer x",
            True,
        )
        assert row.health == "unknown"

    @pytest.mark.parametrize(
        ("url", "secret"),
        [("http://a.example/h", SECRET), ("https://a.example/h", "")],
    )
    def test_the_database_refuses_plain_http_and_a_missing_secret(
        self, url: str, secret: str
    ) -> None:
        manager = AgentFactory.create()

        with pytest.raises(IntegrityError), transaction.atomic():
            workspace_webhook_gateway.save(manager.workspace_id, manager.id, url, secret)


@pytest.mark.integration
@pytest.mark.django_db
class TestEnabled:
    def test_find_enabled_sees_it_only_while_it_is_on(self) -> None:
        subscription = WorkspaceWebhookFactory.create()
        workspace_id = subscription.workspace_id

        assert workspace_webhook_gateway.find_enabled(workspace_id) is None
        assert workspace_webhook_gateway.set_enabled(workspace_id, True) is True
        found = workspace_webhook_gateway.find_enabled(workspace_id)
        assert found is not None and found.pk == subscription.pk
        assert workspace_webhook_gateway.set_enabled(workspace_id, False) is True
        assert workspace_webhook_gateway.find_enabled(workspace_id) is None

    def test_set_enabled_without_a_webhook_is_false(self) -> None:
        assert (
            workspace_webhook_gateway.set_enabled(AgentFactory.create().workspace_id, True) is False
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestHealth:
    def test_a_failure_then_a_success(self) -> None:
        subscription = WorkspaceWebhookFactory.create()

        workspace_webhook_gateway.record_failure(subscription.pk, 503, "HTTP 503" + "x" * 300)
        subscription.refresh_from_db()
        assert (subscription.health, subscription.last_status_code) == ("failing", 503)
        assert len(subscription.last_error) == 200
        assert subscription.last_failure_at is not None

        workspace_webhook_gateway.record_success(subscription.pk, 204)
        subscription.refresh_from_db()
        assert (subscription.health, subscription.last_status_code, subscription.last_error) == (
            "healthy",
            204,
            "",
        )
        assert subscription.last_success_at is not None


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateForSubscription:
    def test_replay_of_the_same_event_creates_no_second_row(self) -> None:
        subscription = WorkspaceWebhookFactory.create()
        task = TaskFactory.create(column__board__workspace=subscription.workspace)

        def create() -> bool:
            return delivery_gateway.create_for_subscription(
                uuid4(), subscription.pk, subscription.manager_agent_id, task.pk, "e", "ev-1", {}
            )

        assert (create(), create()) == (True, False)
        [row] = WebhookDelivery.objects.all()
        assert (row.subscription_id, row.agent_id, row.event_id) == (
            subscription.pk,
            subscription.manager_agent_id,
            "ev-1",
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestFindAndLock:
    def test_find_sees_it_on_or_off_and_none_without_one(self) -> None:
        subscription = WorkspaceWebhookFactory.create()
        other = AgentFactory.create()

        found = workspace_webhook_gateway.find(subscription.workspace_id)

        assert found is not None and found.pk == subscription.pk
        assert found.manager_agent.name == "Manager"
        assert workspace_webhook_gateway.find(other.workspace_id) is None

    def test_lock_returns_the_row_inside_a_transaction(self) -> None:
        subscription = WorkspaceWebhookFactory.create()

        with transaction.atomic():
            locked = workspace_webhook_gateway.lock(subscription.workspace_id)
            missing = workspace_webhook_gateway.lock(subscription.workspace_id + 1000)

        assert locked is not None and locked.pk == subscription.pk
        assert missing is None


@pytest.mark.integration
@pytest.mark.django_db
class TestSecretAndHealth:
    def test_set_secret_replaces_only_the_secret(self) -> None:
        subscription = WorkspaceWebhookFactory.create(enabled=True)

        workspace_webhook_gateway.set_secret(subscription.workspace_id, SECRET)

        row = WorkspaceWebhook.objects.get(pk=subscription.pk)
        assert (row.secret, row.url, row.enabled) == (SECRET, subscription.url, True)

    def test_reset_health_forgets_the_last_outcome(self) -> None:
        subscription = WorkspaceWebhookFactory.create()
        workspace_webhook_gateway.record_success(subscription.pk, 200)
        workspace_webhook_gateway.record_failure(subscription.pk, 500, "HTTP 500")

        workspace_webhook_gateway.reset_health(subscription.workspace_id)

        row = WorkspaceWebhook.objects.get(pk=subscription.pk)
        assert (row.health, row.last_status_code, row.last_error) == ("unknown", None, "")
        assert (row.last_success_at, row.last_failure_at) == (None, None)

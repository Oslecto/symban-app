from datetime import timedelta

import pytest
from django.utils import timezone

from apps.integrations.domain.form_sending import BlockedReason
from apps.integrations.factories import (
    FormIntegrationFactory,
    IntegrationDeliveryFactory,
    IntegrationFactory,
)
from apps.integrations.gateways import ratelimit_gateway
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.list_integration_deliveries import TOOL
from apps.tasks.factories import TaskFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestListIntegrationDeliveries:
    def test_lists_what_each_delivery_did_and_never_its_content(self) -> None:
        integration = IntegrationFactory.create()
        task = TaskFactory.create(column=integration.column, key="K7")
        now = timezone.now()
        applied = IntegrationDeliveryFactory.create(
            integration=integration,
            key="req-1",
            status="applied",
            effect="created",
            task=task,
            replays=1,
            extracted={},
            applied_at=now,
            created_at=now,
        )
        rejected = IntegrationDeliveryFactory.create(
            integration=integration,
            key="",
            status="rejected",
            reason="Signature does not match.",
            extracted={},
            created_at=now - timedelta(minutes=1),
        )
        waiting = IntegrationDeliveryFactory.create(
            integration=integration, created_at=now - timedelta(minutes=2)
        )

        result = TOOL.handler(
            FakeAgent(workspace_id=integration.board.workspace_id),
            {"integration_id": integration.pk},
        )

        assert result["deliveries"] == [
            {
                "id": applied.pk,
                "status": "applied",
                "effect": "created",
                "reason": "",
                "task": {"id": task.pk, "key": "K7", "title": task.title},
                "replays": 1,
                "created_at": now.isoformat(),
                "applied_at": now.isoformat(),
            },
            {
                "id": rejected.pk,
                "status": "rejected",
                "effect": None,
                "reason": "Signature does not match.",
                "task": None,
                "replays": 0,
                "created_at": rejected.created_at.isoformat(),
                "applied_at": None,
            },
            {
                "id": waiting.pk,
                "status": "received",
                "effect": None,
                "reason": "",
                "task": None,
                "replays": 0,
                "created_at": waiting.created_at.isoformat(),
                "applied_at": None,
            },
        ]
        # A delivery waiting for the worker still holds its extracted title:
        # the tool never shows it.
        assert "Disk full" not in str(result)

    def test_limit_keeps_the_newest(self) -> None:
        integration = IntegrationFactory.create()
        newest = IntegrationDeliveryFactory.create(integration=integration)
        IntegrationDeliveryFactory.create(
            integration=integration, created_at=timezone.now() - timedelta(hours=1)
        )

        result = TOOL.handler(
            FakeAgent(workspace_id=integration.board.workspace_id),
            {"integration_id": integration.pk, "limit": 1},
        )

        assert [item["id"] for item in result["deliveries"]] == [newest.pk]

    def test_an_integration_of_another_workspace_is_a_tool_error(self) -> None:
        integration = IntegrationFactory.create()

        with pytest.raises(ToolError, match="not an integration of your workspace"):
            TOOL.handler(
                FakeAgent(workspace_id=IntegrationFactory.create().board.workspace_id),
                {"integration_id": integration.pk},
            )

    def test_a_form_counts_the_sendings_it_turned_away(self) -> None:
        # K135.2: refused sendings write no delivery, only a counter.
        integration = FormIntegrationFactory.create()
        ratelimit_gateway.count_blocked(
            integration.public_id, BlockedReason.SPAM_CHECK, timezone.now()
        )

        result = TOOL.handler(
            FakeAgent(workspace_id=integration.board.workspace_id),
            {"integration_id": integration.pk},
        )

        assert result["blocked_last_24h"] == {"spam_check": 1, "too_many": 0}

    def test_a_webhook_has_no_blocked_count(self) -> None:
        integration = IntegrationFactory.create()

        result = TOOL.handler(
            FakeAgent(workspace_id=integration.board.workspace_id),
            {"integration_id": integration.pk},
        )

        assert result["blocked_last_24h"] is None

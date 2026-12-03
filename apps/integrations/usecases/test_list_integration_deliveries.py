from datetime import timedelta

import pytest
from django.utils import timezone

from apps.integrations.domain.exceptions import IntegrationNotFound
from apps.integrations.factories import IntegrationDeliveryFactory, IntegrationFactory
from apps.integrations.usecases import list_integration_deliveries
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestListIntegrationDeliveries:
    def test_newest_first_up_to_the_limit(self) -> None:
        integration = IntegrationFactory.create()
        now = timezone.now()
        old = IntegrationDeliveryFactory.create(
            integration=integration, created_at=now - timedelta(hours=1)
        )
        new = IntegrationDeliveryFactory.create(integration=integration, created_at=now)
        IntegrationDeliveryFactory.create()
        workspace_id = integration.board.workspace_id

        assert list_integration_deliveries.execute(workspace_id, integration.pk) == [new, old]
        assert list_integration_deliveries.execute(workspace_id, integration.pk, limit=1) == [new]

    def test_another_workspaces_integration_is_not_found(self) -> None:
        integration = IntegrationFactory.create()

        with pytest.raises(IntegrationNotFound):
            list_integration_deliveries.execute(WorkspaceFactory.create().pk, integration.pk)

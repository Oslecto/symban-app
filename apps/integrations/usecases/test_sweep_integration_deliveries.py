from datetime import timedelta

import pytest
from django.utils import timezone

from apps.integrations.domain.deliveries import KEEP_REJECTED
from apps.integrations.factories import IntegrationDeliveryFactory, IntegrationFactory
from apps.integrations.models import IntegrationDelivery
from apps.integrations.usecases import sweep_integration_deliveries


@pytest.mark.integration
@pytest.mark.django_db
class TestSweepIntegrationDeliveries:
    def test_idempotent_deletes_old_and_excess_rejected_deliveries_once(self) -> None:
        integration = IntegrationFactory.create()
        now = timezone.now()
        IntegrationDeliveryFactory.create(
            integration=integration, created_at=now - timedelta(days=8)
        )
        kept = IntegrationDeliveryFactory.create(
            integration=integration, created_at=now - timedelta(days=6)
        )
        for n in range(KEEP_REJECTED + 2):
            IntegrationDeliveryFactory.create(
                integration=integration,
                status="rejected",
                key="",
                created_at=now - timedelta(seconds=n),
            )

        first = sweep_integration_deliveries.execute()
        second = sweep_integration_deliveries.execute()

        assert (first, second) == (3, 0)
        assert IntegrationDelivery.objects.filter(status="rejected").count() == KEEP_REJECTED
        assert IntegrationDelivery.objects.filter(pk=kept.pk).exists()

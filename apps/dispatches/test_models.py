import pytest

from apps.dispatches.domain.health import WebhookHealth
from apps.dispatches.domain.statuses import DeliveryStatus
from apps.dispatches.models import DELIVERY_STATUSES, WEBHOOK_HEALTH_STATES


@pytest.mark.unit
def test_model_statuses_mirror_the_domain() -> None:
    assert tuple(status.value for status in DeliveryStatus) == DELIVERY_STATUSES


@pytest.mark.unit
def test_model_health_states_mirror_the_domain() -> None:
    assert tuple(state.value for state in WebhookHealth) == WEBHOOK_HEALTH_STATES

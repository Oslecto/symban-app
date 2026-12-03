from django.utils.timezone import now

from apps.integrations.domain.entities import Preset
from apps.integrations.domain.exceptions import RateLimitUnavailable
from apps.integrations.domain.form_sending import BlockedReason
from apps.integrations.gateways import integration_gateway, ratelimit_gateway
from core.user_action import user_action


@user_action("list_integration_deliveries")
def execute(workspace_id: int, integration_id: int) -> dict[BlockedReason, int] | None:
    """A public form's sendings turned away in the last 24 h, by reason
    (K135.2, ADR-003): they write no delivery, only a counter. None for an
    integration that is not a form, and when the counters cannot be read
    (Redis down).

    Raises IntegrationNotFound (also another workspace's).
    """
    integration = integration_gateway.get_integration(workspace_id, integration_id)
    if integration.preset != Preset.FORM:
        return None
    try:
        return ratelimit_gateway.blocked_since(integration.public_id, now())
    except RateLimitUnavailable:
        return None

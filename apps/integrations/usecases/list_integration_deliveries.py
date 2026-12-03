from typing import TYPE_CHECKING

from apps.integrations.gateways import delivery_gateway, integration_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.integrations.models import IntegrationDelivery

DEFAULT_LIMIT = 50


@user_action("list_integration_deliveries")
def execute(
    workspace_id: int, integration_id: int, limit: int = DEFAULT_LIMIT
) -> list["IntegrationDelivery"]:
    """An integration's deliveries of the last 7 days (the sweep keeps no
    more), newest first, each with its task: what came in, what it did and
    why one was refused. Never a body (none is kept).

    Raises IntegrationNotFound (also another workspace's).
    """
    integration_gateway.get_integration(workspace_id, integration_id)
    return delivery_gateway.list_recent(integration_id, limit=limit)

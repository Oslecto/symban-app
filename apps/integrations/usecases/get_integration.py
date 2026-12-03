from typing import TYPE_CHECKING

from apps.integrations.gateways import integration_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.integrations.models import Integration


# The integrations page's detail; agents read the same integration with
# list_integrations (K134.5).
@user_action("list_integrations")
def execute(workspace_id: int, integration_id: int) -> "Integration":
    """One integration of the workspace, with its board, column and
    assignee. Raises IntegrationNotFound (also another workspace's)."""
    return integration_gateway.get_integration(workspace_id, integration_id)

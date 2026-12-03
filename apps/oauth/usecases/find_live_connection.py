from typing import TYPE_CHECKING

from apps.agents.gateways import workspace_token_gateway
from apps.workspaces.gateways import membership_gateway

if TYPE_CHECKING:
    from apps.agents.models import WorkspaceToken


def execute(application_id: int, user_id: int | None) -> "WorkspaceToken | None":
    """The OAuth connection a token of this client and person acts through,
    or None when it must not act at all (K107, review of #192):

    - no person (a client_credentials token, a deleted approver);
    - no live connection of that person to that client (revoked, never
      approved);
    - the person deactivated, or no longer a member of the connection's
      workspace: the connection lasts only while its approver does.

    Checked on every /mcp request and before the toolkit issues tokens (a
    code exchange or a refresh), which does not check `is_active` itself.
    Read-only.
    """
    if user_id is None:
        return None
    connection = workspace_token_gateway.find_active_connection(application_id, user_id)
    if connection is None:
        return None
    if not membership_gateway.is_active_member(connection.workspace_id, user_id):
        return None
    return connection

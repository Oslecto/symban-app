from typing import TYPE_CHECKING

from apps.agents.gateways import workspace_token_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.models import WorkspaceToken


@user_action(ui_only=True)
def execute(workspace_id: int) -> list["WorkspaceToken"]:
    """The workspace's live OAuth connections (K107), oldest first, with
    the client and the person who approved each. Read-only.

    UI-only like the rest of credential management (ADR-001, Exceptions).
    """
    return workspace_token_gateway.list_active_connections(workspace_id)

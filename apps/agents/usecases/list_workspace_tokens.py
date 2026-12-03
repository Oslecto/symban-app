from typing import TYPE_CHECKING

from apps.agents.gateways import workspace_token_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.models import WorkspaceToken


@user_action(ui_only=True)
def execute(workspace_id: int) -> list["WorkspaceToken"]:
    """The workspace's working MCP tokens, oldest first: label and prefix,
    never the token (only its hash is stored). Read-only.

    UI-only like the rest of credential management (ADR-001, Exceptions):
    an agent has no use for the list of credentials that reach it.
    """
    return workspace_token_gateway.list_active_tokens(workspace_id)

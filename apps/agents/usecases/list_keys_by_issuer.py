from typing import TYPE_CHECKING

from apps.agents.gateways import workspace_token_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.models import WorkspaceToken


@user_action(ui_only=True)
def execute(workspace_id: int) -> dict[int | None, list["WorkspaceToken"]]:
    """The workspace's working access keys (static tokens), oldest first,
    grouped by the person who created or last rotated each one: the person
    who saw its current value. Keys of a deleted person sit under None.
    Read-only.

    Removing a person revokes their OAuth connections but not these keys
    (K143: the owner chose to warn only), so the remove confirmation lists
    them. UI-only like the rest of credential management (ADR-001,
    Exceptions).
    """
    keys: dict[int | None, list[WorkspaceToken]] = {}
    for token in workspace_token_gateway.list_active_tokens(workspace_id):
        keys.setdefault(token.created_by_id, []).append(token)
    return keys

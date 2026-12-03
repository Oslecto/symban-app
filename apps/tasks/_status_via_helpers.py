"""Test builders for K240: the credential an agent's status change comes
through, as /mcp binds it (request_credential)."""

from apps.agents.domain.credentials import AuthContext
from apps.agents.gateways import workspace_token_gateway
from apps.oauth.factories import oauth_connection
from apps.workspaces.factories import UserFactory


def oauth_auth(workspace_id: int, person_id: int | None = None) -> AuthContext:
    """A person's OAuth connection to the workspace (a new person unless
    given)."""
    row = oauth_connection(workspace_id, person_id or UserFactory.create().pk)
    return AuthContext.for_oauth(workspace_id, row.pk)


def token_auth(workspace_id: int, label: str) -> AuthContext:
    """A static workspace token with that label."""
    row = workspace_token_gateway.create_token(
        workspace_id, label, f"p{label}"[:16], f"hash-{label}", UserFactory.create().pk
    )
    return AuthContext.for_workspace_token(workspace_id, row.pk)

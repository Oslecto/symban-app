from django.conf import settings

from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.exceptions import InvalidToken
from apps.agents.domain.tokens import hash_token, is_oauth_access_token, is_static_token
from apps.agents.gateways import token_gateway, workspace_token_gateway
from apps.oauth.domain.discovery import MCP_SCOPE, reaches_mcp
from apps.oauth.gateways import oauth_token_gateway
from apps.oauth.usecases import find_live_connection


def execute(raw: str) -> AuthContext:
    """Who a raw MCP token authenticates: an agent token gives its agent and
    the agent's workspace (the legacy path), a workspace token gives the
    workspace and no agent, and an OAuth access token (K107) gives the
    workspace of the connection it resolves to, and no agent.

    Agent and workspace tokens share the `sym_` scheme (domain/tokens.py),
    so the hash is looked up in each table; a 256-bit random token cannot be
    in both. An OAuth token is routed by its own `symo_` scheme. Any other
    scheme is refused before the lookup: rows of kanban.ia's `kia_` tokens
    may still be stored, and K116.2 ended them.
    Raises InvalidToken for an unknown, expired or revoked token, and for
    the token of an archived agent (K109). Read-mostly:
    the only write is `last_used_at`, which a repeat simply moves forward.
    """
    if is_oauth_access_token(raw):
        return _authenticate_oauth(raw)
    if not is_static_token(raw):
        raise InvalidToken()
    token_hash = hash_token(raw)
    agent_token = token_gateway.find_active_token(token_hash)
    if agent_token is not None:
        # K109: an archived agent's token is kept, not revoked, so a
        # restore brings it back; meanwhile it reads as any invalid token.
        if agent_token.agent.archived_at is not None:
            raise InvalidToken()
        token_gateway.mark_used(agent_token.id)
        workspace_id = agent_token.agent.workspace_id
        return AuthContext.for_agent_token(workspace_id, agent_token.id, agent_token.agent_id)
    workspace_token = workspace_token_gateway.find_active_token(token_hash)
    if workspace_token is None:
        raise InvalidToken()
    workspace_token_gateway.mark_used(workspace_token.id)
    return AuthContext.for_workspace_token(
        workspace_token.workspace_id, workspace_token.id, person_id=workspace_token.created_by_id
    )


def _authenticate_oauth(raw: str) -> AuthContext:
    """The token must be live, meant for /mcp (D7) with the `mcp` scope, and
    its client and person must still have a connection the person may use
    (find_live_connection): revoking the connection, deactivating the person
    or removing them from the workspace ends every token at once (D19), even
    before the toolkit's rows are gone."""
    token = oauth_token_gateway.find_live_access_token(raw)
    if (
        token is None
        or not reaches_mcp(token.resource, settings.PUBLIC_BASE_URL)
        or MCP_SCOPE not in token.scope.split()
    ):
        raise InvalidToken()
    connection = find_live_connection.execute(token.application_id, token.user_id)
    if connection is None:
        raise InvalidToken()
    workspace_token_gateway.mark_used(connection.id)
    return AuthContext.for_oauth(
        connection.workspace_id, connection.id, person_id=connection.created_by_id
    )

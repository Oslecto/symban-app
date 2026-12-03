import secrets

from django.db import transaction

from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.domain.tokens import issue_token
from apps.agents.gateways import agent_gateway, token_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, agent_id: int) -> str:
    """Generate the agent's MCP token, revoking the previous one, and return
    the raw token. Only its hash is stored.

    It changes no task, so it writes no timeline entry; an audit entry is #100.

    Raises AgentNotFound when the agent is not in the workspace.
    """
    issued = issue_token(secrets.token_urlsafe(32))
    with transaction.atomic():
        if agent_gateway.lock_agent(workspace_id, agent_id) is None:
            raise AgentNotFound()
        token_gateway.revoke_active_token(agent_id)
        token_gateway.create_token(agent_id, issued.prefix, issued.token_hash)
    return issued.raw

from django.db import transaction

from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.gateways import agent_gateway, token_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, agent_id: int) -> None:
    """Revoke the agent's MCP token. Safe to repeat: with no working token
    left, it changes nothing.

    UI-only (ADR-001, Exceptions). Raises AgentNotFound when the agent is not
    in the workspace.
    """
    with transaction.atomic():
        if agent_gateway.lock_agent(workspace_id, agent_id) is None:
            raise AgentNotFound()
        token_gateway.revoke_active_token(agent_id)

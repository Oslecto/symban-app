from typing import TYPE_CHECKING

from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.gateways import agent_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.models import Agent


@user_action("list_agents")
def execute(agent_id: int) -> "Agent":
    """One agent by id, with its workspace. Read-only, so it takes no actor.

    The MCP server (#10) calls it after authenticate_token to scope
    every tool to the calling agent's workspace. Raises AgentNotFound.
    """
    agent = agent_gateway.find_agent(agent_id)
    if agent is None:
        raise AgentNotFound()
    return agent

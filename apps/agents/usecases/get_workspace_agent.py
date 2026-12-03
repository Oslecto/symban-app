from typing import TYPE_CHECKING

from apps.agents.domain.exceptions import AgentArchived, AgentNotFound
from apps.agents.gateways import agent_gateway

if TYPE_CHECKING:
    from apps.agents.models import Agent


def execute(workspace_id: int, agent_id: int) -> "Agent":
    """The agent `agent_id` of the workspace `workspace_id`. Read-only, so it
    takes no actor.

    The MCP server (K31.2) resolves each write's `as_agent` with it: the
    credential decides the workspace, the argument decides the agent. An
    agent of another workspace raises the same AgentNotFound as an unknown
    id, so a caller cannot probe other workspaces' agent ids. An archived
    agent cannot act (K109): AgentArchived.
    """
    agent = agent_gateway.find_agent_in_workspace(workspace_id, agent_id)
    if agent is None:
        raise AgentNotFound()
    if agent.archived_at is not None:
        raise AgentArchived(agent_id)
    return agent

"""The role use cases' guard (K44.3): a role is reached through its
workspace. PlaybookRevision does not tie an agent to the revision's
workspace by itself, so every role use case checks the agent first."""

from typing import TYPE_CHECKING

from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.gateways import agent_gateway
from apps.playbooks.domain.entities import Subject

if TYPE_CHECKING:
    from apps.agents.models import Agent


def role_of(workspace_id: int, agent_id: int) -> tuple["Agent", Subject]:
    """The agent and its role's subject. An agent of another workspace
    raises the same AgentNotFound as an unknown id, so a caller cannot
    probe other workspaces."""
    agent = agent_gateway.find_agent_in_workspace(workspace_id, agent_id)
    if agent is None:
        raise AgentNotFound()
    return agent, Subject(workspace_id, agent.board_id, agent.pk)

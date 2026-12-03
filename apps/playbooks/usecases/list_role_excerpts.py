from apps.playbooks.domain.entities import RoleExcerpt, role_excerpt
from apps.playbooks.gateways import revision_gateway
from core.user_action import user_action


@user_action("get_agent_role")
def execute(workspace_id: int) -> dict[int, RoleExcerpt]:
    """The start of each agent's role, by agent id, for the agents page
    (K44.4); an agent with no role, or an empty one, is left out. An agent
    reads a role whole with get_agent_role. Read-only."""
    roles = revision_gateway.latest_roles(workspace_id)
    return {
        agent_id: role_excerpt(revision.content)
        for agent_id, revision in roles.items()
        if revision.content.strip()
    }

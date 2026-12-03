from apps.agents.gateways import avatar_storage_gateway
from core.user_action import user_action


@user_action("update_agent")
def execute() -> bool:
    """Whether this deployment can store profile images (K219): the agent's
    modal shows its Image field only then. An agent learns the same from
    update_agent, which answers "Images are not configured on this server."
    """
    return avatar_storage_gateway.is_configured()

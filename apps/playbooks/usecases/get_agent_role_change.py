from apps.playbooks.domain.entities import RevisionChange
from apps.playbooks.usecases import _documents, _roles
from core.user_action import user_action


@user_action("get_agent_role")
def execute(workspace_id: int, agent_id: int, version: int) -> RevisionChange:
    """One version of an agent's role diffed against the version before
    it, for its history page (K44.4). An agent reads the same with
    get_agent_role(version) and get_agent_role(version - 1). Read-only.

    Raises AgentNotFound (also another workspace's agent) or
    RevisionNotFound.
    """
    _, subject = _roles.role_of(workspace_id, agent_id)
    return _documents.change(subject, version)

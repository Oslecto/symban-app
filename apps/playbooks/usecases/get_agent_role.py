from apps.playbooks.domain.entities import AgentRole
from apps.playbooks.usecases import _documents, _roles
from core.user_action import user_action


@user_action("get_agent_role")
def execute(workspace_id: int, agent_id: int, version: int | None = None) -> AgentRole:
    """The role of an agent of the workspace: its current version, or
    `version`. Read-only.

    Raises AgentNotFound (also for an agent of another workspace) or
    RevisionNotFound.
    """
    agent, subject = _roles.role_of(workspace_id, agent_id)
    revision = _documents.read(subject, version)
    return AgentRole(
        agent.pk, agent.name, agent.color, revision, agent_archived=agent.archived_at is not None
    )

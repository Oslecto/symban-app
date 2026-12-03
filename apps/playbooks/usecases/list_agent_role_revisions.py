from apps.playbooks.domain.entities import RevisionSummary
from apps.playbooks.usecases import _documents, _roles
from core.user_action import user_action


@user_action("list_agent_role_revisions")
def execute(
    workspace_id: int,
    agent_id: int,
    limit: int | None = None,
    before_version: int | None = None,
) -> list[RevisionSummary]:
    """An agent's role history, as list_playbook_revisions for the
    playbook. Raises AgentNotFound (also another workspace's agent)."""
    _, subject = _roles.role_of(workspace_id, agent_id)
    return _documents.history(subject, limit, before_version)

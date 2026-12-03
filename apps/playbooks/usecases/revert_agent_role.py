from typing import TYPE_CHECKING

from apps.playbooks.domain.entities import SaveResult
from apps.playbooks.usecases import _documents, _roles
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.actors import Actor
    from apps.agents.domain.events import AgentEvent


@user_action("revert_agent_role")
def execute(
    workspace_id: int,
    agent_id: int,
    to_version: int,
    *,
    base_version: int | None = None,
    actor: "Actor",
    event: "AgentEvent | None" = None,
) -> SaveResult:
    """Restore the text of an older version of an agent's role as a new
    version by `actor`, as revert_playbook does for the playbook.

    Raises AgentNotFound (also another workspace's agent), RevisionNotFound
    or PlaybookChanged.
    """
    _, subject = _roles.role_of(workspace_id, agent_id)
    return _documents.revert(
        subject,
        to_version,
        base_version=base_version,
        actor=actor,
        event=event,
        action="revert_agent_role",
    )

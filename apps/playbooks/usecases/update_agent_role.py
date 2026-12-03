from typing import TYPE_CHECKING

from apps.playbooks.domain.entities import SaveResult
from apps.playbooks.usecases import _documents, _roles
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.actors import Actor
    from apps.agents.domain.events import AgentEvent


@user_action("update_agent_role")
def execute(
    workspace_id: int,
    agent_id: int,
    content: str,
    *,
    base_version: int | None = None,
    actor: "Actor",
    event: "AgentEvent | None" = None,
) -> SaveResult:
    """Save `content` as the next version of an agent's role, by `actor`.
    Any person of the workspace, or an agent of the same board as `agent_id`
    (K57.4), may edit the role, with no approval in this phase (the owner,
    06/11/2026); the history is the record. `base_version` and `event` work as in update_playbook.

    Raises AgentNotFound (also another workspace's agent), ContentTooLong
    (over 10,000 characters), ActingAgentOnAnotherBoard or PlaybookChanged.
    """
    _, subject = _roles.role_of(workspace_id, agent_id)
    return _documents.update(
        subject,
        content,
        base_version=base_version,
        actor=actor,
        event=event,
        action="update_agent_role",
    )

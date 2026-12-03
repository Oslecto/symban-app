from typing import TYPE_CHECKING

from apps.playbooks.domain.entities import Document, SaveResult
from apps.playbooks.usecases import _documents
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.actors import Actor
    from apps.agents.domain.events import AgentEvent


@user_action("revert_playbook")
def execute(
    workspace_id: int,
    to_version: int,
    *,
    base_version: int | None = None,
    actor: "Actor",
    event: "AgentEvent | None" = None,
    board_id: int | None = None,
    document: Document = Document.PLAYBOOK,
    person_id: int | None = None,
) -> SaveResult:
    """Restore the text of the playbook's `to_version` as a new version by
    `actor`, which records `reverted_from_version`. The history is never
    rewritten. Restoring the text it already has saves nothing.

    `base_version` and `event` work as in update_playbook.

    `board_id` as in update_playbook.

    Raises RevisionNotFound, PlaybookChanged, BoardNotFound or
    PlaybookNeedsABoard.
    """
    subject = _documents.playbook_subject(workspace_id, board_id, document, person_id)
    return _documents.revert(
        subject,
        to_version,
        base_version=base_version,
        actor=actor,
        event=event,
        action="revert_playbook",
    )

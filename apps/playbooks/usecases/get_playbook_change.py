from apps.playbooks.domain.entities import Document, RevisionChange
from apps.playbooks.usecases import _documents
from core.user_action import user_action


@user_action("get_playbook")
def execute(
    workspace_id: int,
    version: int,
    *,
    board_id: int | None = None,
    document: Document = Document.PLAYBOOK,
    person_id: int | None = None,
) -> RevisionChange:
    """The playbook's `version` diffed against the version before it, for
    its history page. An agent reads the same with get_playbook(version)
    and get_playbook(version - 1). Read-only. `board_id` as in get_playbook.

    Raises RevisionNotFound, BoardNotFound or PlaybookNeedsABoard.
    """
    return _documents.change(
        _documents.playbook_subject(workspace_id, board_id, document, person_id), version
    )

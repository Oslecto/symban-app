from apps.playbooks.domain.entities import Document, RevisionSummary
from apps.playbooks.usecases import _documents
from core.user_action import user_action


@user_action("list_playbook_revisions")
def execute(
    workspace_id: int,
    limit: int | None = None,
    before_version: int | None = None,
    *,
    board_id: int | None = None,
    document: Document = Document.PLAYBOOK,
    person_id: int | None = None,
) -> list[RevisionSummary]:
    """The playbook's history, newest first: up to `limit` versions (20, at
    most 50), only those below `before_version` when given (the next page).
    Each with its +/- lines against the version before; no text. Read-only.
    `board_id` as in get_playbook.

    Raises BoardNotFound or PlaybookNeedsABoard.
    """
    subject = _documents.playbook_subject(workspace_id, board_id, document, person_id)
    return _documents.history(subject, limit, before_version)

from apps.playbooks.domain.entities import Document, Revision
from apps.playbooks.usecases import _documents
from core.user_action import user_action


@user_action("get_playbook")
def execute(
    workspace_id: int,
    version: int | None = None,
    *,
    board_id: int | None = None,
    document: Document = Document.PLAYBOOK,
    person_id: int | None = None,
) -> Revision | None:
    """The playbook of `board_id` (K57), or of the workspace's oldest board
    without one: its current version, or `version` (how the text before a
    change is read). None when it has no version yet. Read-only, so it
    takes no actor.

    `document` KEEP_RUNNING (K438): the board's "Keep it running"
    instruction instead of its playbook, kept the same way (5,000
    characters). The other playbook use cases take it too.

    Raises RevisionNotFound for a version that does not exist,
    BoardNotFound for a board of another workspace, or PlaybookNeedsABoard
    while the workspace has no board.
    """
    return _documents.read(
        _documents.playbook_subject(workspace_id, board_id, document, person_id), version
    )

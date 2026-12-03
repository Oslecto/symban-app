from typing import TYPE_CHECKING

from apps.playbooks.domain.entities import Document, SaveResult
from apps.playbooks.usecases import _documents
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.actors import Actor
    from apps.agents.domain.events import AgentEvent


@user_action("update_playbook")
def execute(
    workspace_id: int,
    content: str,
    *,
    base_version: int | None = None,
    actor: "Actor",
    event: "AgentEvent | None" = None,
    board_id: int | None = None,
    document: Document = Document.PLAYBOOK,
    person_id: int | None = None,
) -> SaveResult:
    """Save `content` as the next version of the playbook of `board_id`
    (K57; the workspace's oldest board without one), by `actor` (K44). No approval in this phase (the owner, 06/11/2026): the history is the
    record.

    `base_version` is the version the caller read: when someone saved since,
    PlaybookChanged and nothing is saved (the UI always sends it). The same
    text as the current one saves nothing and answers `changed: False`.

    Idempotency (CLAUDE.md): the MCP tool passes `event`, claimed before the
    save in the same transaction; a replay answers the first call's result
    and saves nothing, even if someone saved since. A call that fails rolls
    the claim back, so the agent can retry with the same id.

    `document` KEEP_RUNNING (K438): the board's "Keep it running"
    instruction instead of its playbook, kept the same way (5,000
    characters). The other playbook use cases take it too.
    With `person_id` too (K438.2), that person's own instruction for the
    board: the adapters pass the signed-in person or the MCP credential's,
    never an id from the input, so nobody reaches another person's.

    Raises ContentTooLong (over 20,000 characters), PlaybookChanged,
    BoardNotFound for a board of another workspace, or PlaybookNeedsABoard
    in a workspace without boards.
    """
    subject = _documents.playbook_subject(workspace_id, board_id, document, person_id)
    return _documents.update(
        subject,
        content,
        base_version=base_version,
        actor=actor,
        event=event,
        action="update_playbook",
    )

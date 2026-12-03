"""What the playbook and the role use cases share (K44): both are a
Subject's versions, so reading, the history, saving (the compare and set
on the version) and reverting (with the MCP replay) live here once. The
public use cases decide the subject and check it belongs to the caller's
workspace: a role through its agent (_roles), a playbook through its board
(playbook_board, K57)."""

from collections.abc import Collection
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.gateways import board_gateway
from apps.playbooks.domain.entities import (
    Document,
    Revision,
    RevisionChange,
    RevisionSummary,
    SaveResult,
    Subject,
    page_size,
    revision_change,
    summarize_page,
)
from apps.playbooks.domain.exceptions import (
    PlaybookChanged,
    PlaybookNeedsABoard,
    RevisionNotFound,
)
from apps.playbooks.domain.text import checked_content
from apps.playbooks.gateways import revision_gateway

if TYPE_CHECKING:
    from apps.agents.domain.actors import Actor
    from apps.agents.domain.events import AgentEvent
    from apps.boards.models import Board


def playbook_board(
    workspace_id: int, board_id: int | None, within: "Collection[int] | None" = None
) -> "Board | None":
    """The board whose playbook is meant: `board_id`, or the workspace's
    oldest board without one (the default that keeps calls from before K57
    on the playbook they always read); None while the workspace has no
    board. Only the boards `within`, when given (K395). Raises
    BoardNotFound for a board of another workspace or out of `within`."""
    if board_id is not None:
        if within is not None and board_id not in within:
            raise BoardNotFound.in_workspace(board_id)
        return board_gateway.get_board(workspace_id, board_id)
    return board_gateway.oldest_board(workspace_id, within)


def playbook_subject(
    workspace_id: int,
    board_id: int | None,
    document: Document = Document.PLAYBOOK,
    person_id: int | None = None,
) -> Subject:
    """The playbook of playbook_board, or its other `document` (K438): the
    board's, or `person_id`'s own (K438.2). Raises BoardNotFound, or
    PlaybookNeedsABoard while the workspace has no board."""
    board = playbook_board(workspace_id, board_id)
    if board is None:
        raise PlaybookNeedsABoard()
    return Subject(workspace_id, board.id, document=document, person_id=person_id)


def read(subject: Subject, version: int | None) -> Revision | None:
    """The current version, or `version`; None with no version yet.
    Raises RevisionNotFound for a version that does not exist."""
    if version is None:
        return revision_gateway.latest(subject)
    revision = revision_gateway.get(subject, version)
    if revision is None:
        raise RevisionNotFound(version, revision_gateway.latest_version(subject))
    return revision


def change(subject: Subject, version: int) -> RevisionChange:
    """`version` diffed against the version before it. Raises
    RevisionNotFound."""
    current_version = revision_gateway.latest_version(subject)
    revision = revision_gateway.get(subject, version)
    if revision is None:
        raise RevisionNotFound(version, current_version)
    previous = revision_gateway.get(subject, version - 1)
    previous_content = "" if previous is None else previous.content
    return revision_change(revision, previous_content, current_version)


def history(
    subject: Subject, limit: int | None, before_version: int | None
) -> list[RevisionSummary]:
    size = page_size(limit)
    # One more than the page: the oldest one listed is diffed against it.
    newest_first = revision_gateway.list_newest(subject, size + 1, before_version)
    return summarize_page(newest_first, size)


def update(
    subject: Subject,
    content: str,
    *,
    base_version: int | None,
    actor: "Actor",
    event: "AgentEvent | None",
    action: str,
) -> SaveResult:
    """Raises ContentTooLong, ActingAgentOnAnotherBoard or PlaybookChanged;
    see update_playbook."""
    text = checked_content(subject, content)
    with transaction.atomic():
        if (replay := _replayed(event, action)) is not None:
            return replay
        # A board's playbook, or the role of one of its agents (K57.4).
        check_acting_board.execute(actor, subject.board_id)
        result = _write(subject, text, base_version=base_version, actor=actor)
        return _remember(event, result)


def revert(
    subject: Subject,
    to_version: int,
    *,
    base_version: int | None,
    actor: "Actor",
    event: "AgentEvent | None",
    action: str,
) -> SaveResult:
    """Raises ActingAgentOnAnotherBoard, RevisionNotFound or PlaybookChanged;
    see revert_playbook."""
    with transaction.atomic():
        if (replay := _replayed(event, action)) is not None:
            return replay
        # A board's playbook, or the role of one of its agents (K57.4).
        check_acting_board.execute(actor, subject.board_id)
        target = revision_gateway.get(subject, to_version)
        if target is None:
            raise RevisionNotFound(to_version, revision_gateway.latest_version(subject))
        result = _write(
            subject,
            target.content,
            base_version=base_version,
            actor=actor,
            reverted_from_version=to_version,
        )
        return _remember(event, result)


def _replayed(event: "AgentEvent | None", action: str) -> SaveResult | None:
    """The first call's result when `event` was already processed by
    `action` (the tool's name), else None (the event is now claimed). Call
    first, inside the transaction."""
    if event is None or event_gateway.claim(event, action):
        return None
    return SaveResult.from_json(event_gateway.get_result(event))


def _write(
    subject: Subject,
    content: str,
    *,
    base_version: int | None,
    actor: "Actor",
    reverted_from_version: int | None = None,
) -> SaveResult:
    """Save `content` as the version after the current one. A `base_version`
    other than the current one raises PlaybookChanged. Without one the last
    save wins: when someone saves between the read and the insert, it saves
    once more on top of theirs instead of failing on an argument the caller
    never sent. The same text as the current one saves nothing."""
    try:
        return _write_once(subject, content, base_version, actor, reverted_from_version)
    except PlaybookChanged:
        if base_version is not None:
            raise
    try:
        return _write_once(subject, content, None, actor, reverted_from_version)
    except PlaybookChanged as exc:
        # Lost twice in a row: say so without naming a base it never sent.
        raise PlaybookChanged(subject.noun, None, exc.current_version) from exc


def _write_once(
    subject: Subject,
    content: str,
    base_version: int | None,
    actor: "Actor",
    reverted_from_version: int | None,
) -> SaveResult:
    current = revision_gateway.latest(subject)
    current_version = 0 if current is None else current.version
    if base_version is not None and base_version != current_version:
        raise PlaybookChanged(subject.noun, base_version, current_version)
    if current is None and content == "":
        return SaveResult(0, changed=False, reverted_from_version=None, created_at=None)
    if current is not None and current.content == content:
        return SaveResult(current.version, False, current.reverted_from_version, current.created_at)
    revision = revision_gateway.insert(
        subject, current_version + 1, content, actor, reverted_from_version
    )
    return SaveResult(revision.version, True, revision.reverted_from_version, revision.created_at)


def _remember(event: "AgentEvent | None", result: SaveResult) -> SaveResult:
    """Store `result` as the event's, for its replays. Returns it."""
    if event is not None:
        event_gateway.save_result(event, result.to_json())
    return result

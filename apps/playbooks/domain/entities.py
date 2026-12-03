"""The boards' playbooks (K57) and the agents' roles (K44): Markdown texts kept
as a list of versions. The newest version is the current text; there is no
other copy of it."""

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from apps.playbooks.domain.diff import DiffHunk, LineChanges, diff_hunks, line_changes
from apps.tasks.domain.timeline import ActivityAuthor

PLAYBOOK_MAX_LENGTH = 20_000
ROLE_MAX_LENGTH = 10_000
KEEP_RUNNING_MAX_LENGTH = 5_000
DEFAULT_PAGE_SIZE = 20
# Summaries carry no content, but each is diffed against the version
# before it, so a page reads up to 51 texts.
MAX_PAGE_SIZE = 50


class Document(StrEnum):
    """Which of a board's texts a version belongs to (K438). A role is
    always a PLAYBOOK document of its agent."""

    PLAYBOOK = "playbook"
    # The board's own "Keep it running" instruction, added to the default.
    KEEP_RUNNING = "keep_running"


@dataclass(frozen=True)
class Subject:
    """What a version belongs to: a board's playbook (no agent, K57), one
    of its agents' role, or the board's "Keep it running" instruction
    (K438). A role names its agent's board too: the version is stored with
    it. The workspace is what every read is filtered by, so an id of
    another workspace finds nothing."""

    workspace_id: int
    board_id: int
    agent_id: int | None = None
    document: Document = Document.PLAYBOOK
    # K438.2: one person's own "Keep it running" instruction for the board.
    person_id: int | None = None

    def __post_init__(self) -> None:
        if self.person_id is not None and (
            self.document is not Document.KEEP_RUNNING or self.agent_id is not None
        ):
            raise ValueError("Only a Keep it running instruction belongs to a person.")

    @property
    def label(self) -> str:
        if self.document is Document.KEEP_RUNNING:
            return "Instruction"
        return "Playbook" if self.agent_id is None else "Role"

    @property
    def noun(self) -> str:
        return self.label.lower()

    @property
    def max_length(self) -> int:
        if self.document is Document.KEEP_RUNNING:
            return KEEP_RUNNING_MAX_LENGTH
        return PLAYBOOK_MAX_LENGTH if self.agent_id is None else ROLE_MAX_LENGTH


@dataclass(frozen=True)
class Revision:
    """One version. `reverted_from_version` is set when it restored the
    text of that older version."""

    version: int
    content: str
    author: ActivityAuthor
    reverted_from_version: int | None
    created_at: datetime


@dataclass(frozen=True)
class AgentRole:
    """An agent's role (K44.3): the agent it belongs to and its current
    version, or the one asked for; `revision` None with no version yet."""

    agent_id: int
    agent_name: str
    agent_color: str
    revision: Revision | None
    # K109: whoami says when the agent asked about is archived.
    agent_archived: bool = False


@dataclass(frozen=True)
class RoleExcerpt:
    """The start of an agent's role, as its card on the agents page shows
    it: the first lines and whether there is more."""

    text: str
    truncated: bool


EXCERPT_LINES = 3
# An ATX heading: up to 3 spaces, 1 to 6 "#", then a space or the end.
_HEADING = re.compile(r" {0,3}#{1,6}(\s|$)")


def role_excerpt(content: str) -> RoleExcerpt:
    """The first three lines of `content`, leading blank lines and headings
    skipped (K425): the agents list strips the tags off the excerpt, and a
    title would run into the text. A role that is only headings keeps them."""
    lines = content.strip("\n").splitlines()
    start = 0
    while start < len(lines) and (not lines[start].strip() or _HEADING.match(lines[start])):
        start += 1
    if start < len(lines):
        lines = lines[start:]
    return RoleExcerpt("\n".join(lines[:EXCERPT_LINES]), len(lines) > EXCERPT_LINES)


@dataclass(frozen=True)
class RevisionSummary:
    """A version as the history lists it: no text, its size and its diff
    against the version before."""

    version: int
    author: ActivityAuthor
    reverted_from_version: int | None
    created_at: datetime
    length: int
    changes: LineChanges


@dataclass(frozen=True)
class RevisionChange:
    """One version against the one before it, as its page shows it.
    `current_version` says whether it is the current text (and what a
    restore must be based on)."""

    revision: Revision
    hunks: tuple[DiffHunk, ...]
    current_version: int

    @property
    def is_current(self) -> bool:
        return self.revision.version == self.current_version


def revision_change(
    revision: Revision, previous_content: str, current_version: int
) -> RevisionChange:
    hunks = tuple(diff_hunks(previous_content, revision.content))
    return RevisionChange(revision, hunks, current_version)


@dataclass(frozen=True)
class SaveResult:
    """What a save or a revert did. `changed` False: the text was already
    so, and `version` is the current one (0 with no version yet). Stored as
    the MCP event's result, so a replay answers the same."""

    version: int
    changed: bool
    reverted_from_version: int | None
    created_at: datetime | None

    # Any: JSON values, as event_gateway stores them.
    def to_json(self) -> dict[str, Any]:
        created_at = None if self.created_at is None else self.created_at.isoformat()
        return {
            "version": self.version,
            "changed": self.changed,
            "reverted_from_version": self.reverted_from_version,
            "created_at": created_at,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "SaveResult":
        created_at = data["created_at"]
        return cls(
            version=data["version"],
            changed=data["changed"],
            reverted_from_version=data["reverted_from_version"],
            created_at=None if created_at is None else datetime.fromisoformat(created_at),
        )


def page_size(limit: int | None) -> int:
    """How many summaries a history page holds: 20 when not asked, never
    more than 50."""
    return DEFAULT_PAGE_SIZE if limit is None else min(limit, MAX_PAGE_SIZE)


def summarize_page(newest_first: list[Revision], size: int) -> list[RevisionSummary]:
    """The first `size` revisions of `newest_first`, each diffed against the
    next one (its previous version: versions have no gaps). Pass one more
    than `size` so the last summary has its previous text; when there is
    none, the last one is version 1 and is diffed against nothing."""
    summaries = []
    for index, revision in enumerate(newest_first[:size]):
        previous = newest_first[index + 1].content if index + 1 < len(newest_first) else ""
        summaries.append(
            RevisionSummary(
                version=revision.version,
                author=revision.author,
                reverted_from_version=revision.reverted_from_version,
                created_at=revision.created_at,
                length=len(revision.content),
                changes=line_changes(previous, revision.content),
            )
        )
    return summaries

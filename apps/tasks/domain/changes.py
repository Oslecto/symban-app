"""What changed on a board, entry by entry (K66): the changes feed.

`get_board_version` says whether a board changed; `list_changes` says
what: the timeline entries of the board's tasks after a cursor, oldest
first.

Timeline ids are assigned before commit (activity_gateway.board_summary):
an entry that commits late can have a lower id than one already read. So
the cursor only moves past entries older than the settling window, and the
feed is "at least once": the same entry can come twice, readers dedupe by
id.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from apps.tasks.domain.activity import Payload
from apps.tasks.domain.timeline import ActivityEntry, entry_json

DEFAULT_CHANGES_LIMIT = 50
MAX_CHANGES_LIMIT = 200
# A comment goes up to 15000 characters; a page of them would flood an
# agent's context. The full text is one list_activity away.
MAX_CHANGE_TEXT = 280
# Longer than any transaction that writes a timeline entry is open.
SETTLING_WINDOW = timedelta(seconds=10)


@dataclass(frozen=True)
class ChangedTask:
    """The task an entry is about, as it is now (not when the entry was
    written): its current column, archived or not."""

    id: int
    key: str
    title: str
    column_id: int
    column_name: str
    archived: bool


@dataclass(frozen=True)
class Change:
    entry: ActivityEntry
    task: ChangedTask


@dataclass(frozen=True)
class ChangesPage:
    """One page of the feed. `cursor` is what to pass back as `since`;
    `has_more` says entries after the last one returned are already there."""

    board_id: int
    board_name: str
    changes: tuple[Change, ...]
    cursor: int
    has_more: bool


def settled_count(times: Sequence[datetime], now: datetime) -> int:
    """How many of the leading `times` (in feed order) are at least the
    settling window old. Stops at the first fresh one, even when older ones
    follow: a cursor past it could skip an entry still committing."""
    count = 0
    for written in times:
        if now - written < SETTLING_WINDOW:
            break
        count += 1
    return count


def clip_text(text: str) -> tuple[str, bool]:
    """The text cut to MAX_CHANGE_TEXT characters, and whether it was cut."""
    return text[:MAX_CHANGE_TEXT], len(text) > MAX_CHANGE_TEXT


def change_json(change: Change) -> Payload:
    """One change as list_changes sends it: a list_activity entry with its
    task and the text clipped."""
    entry = entry_json(change.entry)
    text, truncated = clip_text(change.entry.text)
    task = change.task
    return {
        "id": entry["id"],
        "kind": entry["kind"],
        "task": {
            "id": task.id,
            "key": task.key,
            "title": task.title,
            "column": {"id": task.column_id, "name": task.column_name},
            "archived": task.archived,
        },
        "actor": entry["actor"],
        "text": text,
        "text_truncated": truncated,
        "payload": entry["payload"],
        "created_at": entry["created_at"],
    }


def clipped_entry_json(entry: ActivityEntry) -> Payload:
    """One entry as get_task embeds it (K203.5): entry_json with the text
    cut to MAX_CHANGE_TEXT and `text_truncated: true` only when it was cut,
    so a short entry stays exactly what list_activity sends."""
    text, truncated = clip_text(entry.text)
    if not truncated:
        return entry_json(entry)
    return {**entry_json(entry), "text": text, "text_truncated": True}

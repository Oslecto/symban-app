"""The task timeline (#9): what happened to a task, by whom.

Every use case that changes a task writes one entry, in its own transaction,
only when it really changed something: a replay writes nothing (CLAUDE.md,
"Idempotency").

What each kind keeps besides the actor (`text` and `payload`):

- created: payload `column` {id, name}, and `parent` {id, name} when it
  was created as a subtask (K54).
- moved: payload `from_column` and `to_column` {id, name}. Only a move to
  another column; a reorder inside one column is not history.
- edited: payload `fields` (the ones that changed, "title" and/or
  "description") and `title`, the new one, when it changed. A checklist
  item set from the description (K34) also has `checklist_item` {index,
  text (raw, as the caller read it), checked}. A parent link set or
  removed (K54) is `fields: ["parent"]` with `parent` and
  `previous_parent`, each {id, name} or None. A dependency added or
  removed (K212) is `fields: ["depends_on"]` with `dependency` {id, key,
  name} and `added` (true, or false when removed), one entry each. A
  card field's value set or cleared (K257.2) is `fields: ["card_field"]`
  with `card_field` {key, name, type}, `cleared` and, unless cleared or
  a long text, `value` (as stored: a date YYYY-MM-DD), one entry per
  field that changed.
- assigned, unassigned: payload `assignee` {kind, id, name}.
- status_changed: payload `agent` {id, name}, `from` and `to` (AgentStatus
  values); `text` is the agent's message, or the webhook error when the
  system put the agent in error.
- comment: `text` is the comment; payload `mentions` [{kind, id}] when it
  mentions someone (K115).
- approval_requested: `text` is the question; payload `request_id`,
  `action_label` and `superseded_request_id` (the open request this one
  replaced, or None); `to` {id, name} when it asked one person (K413).
- approved, replied: `text` is the note or reply; payload `request_id`,
  `question` and `agent` {id, name} (who asked); `for` {id, name} when
  someone else answered a request asked of one person (K413).
- archived, unarchived (#20): payload `column` {id, name}, the column the
  task is in (an archived task keeps it, and goes back to it on restore),
  and `with_parent` {id, name} when a subtask was archived or restored
  together with its parent (K54.2).
- attached, attachment_removed (K85): payload `attachment` {id (the
  attachment's UUID, as text), name (its filename)}.
- approval_withdrawn (K109): an open request closed because the agent that
  asked was archived; the actor is who archived it. Payload `request_id`,
  `question` and `agent` {id, name} (who asked).

A `created` or description `edited` entry whose description added
mentions (K115) also has `mentions_added` [{kind, id}]: only the new ones.

Names in payloads are snapshots: the timeline shows who was assigned then.
"""

from enum import StrEnum
from typing import Any

from apps.tasks.domain.exceptions import InvalidActivityLimit, InvalidComment

# K430: three times the first 5000. Also caps a status message.
MAX_COMMENT_LENGTH = 15_000
# The timeline shows the newest 200 entries (#19); older ones are not paged.
DEFAULT_ACTIVITY_LIMIT = 200
MAX_ACTIVITY_LIMIT = 200

# Any: JSON values (str, int, None, nested objects), per kind as listed above.
Payload = dict[str, Any]


class ActivityKind(StrEnum):
    CREATED = "created"
    MOVED = "moved"
    EDITED = "edited"
    ASSIGNED = "assigned"
    UNASSIGNED = "unassigned"
    STATUS_CHANGED = "status_changed"
    COMMENT = "comment"
    APPROVAL_REQUESTED = "approval_requested"
    APPROVED = "approved"
    REPLIED = "replied"
    ARCHIVED = "archived"
    UNARCHIVED = "unarchived"
    ATTACHED = "attached"
    ATTACHMENT_REMOVED = "attachment_removed"
    APPROVAL_WITHDRAWN = "approval_withdrawn"


def named(item_id: int, name: str) -> Payload:
    """How a payload names a column, an agent or an assignee."""
    return {"id": item_id, "name": name}


def _trimmed(text: str, what: str) -> str:
    # Ends only: inner line breaks are the author's formatting (v6 keeps them).
    trimmed = text.strip()
    if len(trimmed) > MAX_COMMENT_LENGTH:
        raise InvalidComment(f"{what} must be at most {MAX_COMMENT_LENGTH} characters.")
    return trimmed


def normalize_comment(text: str) -> str:
    """Raises InvalidComment when nothing is left, it is too long or it has
    a NUL (Postgres cannot store one; K36)."""
    if "\x00" in text:
        raise InvalidComment("A comment cannot contain a NUL character.")
    comment = _trimmed(text, "A comment")
    if not comment:
        raise InvalidComment("A comment needs some text.")
    return comment


def normalize_status_message(text: str) -> str:
    """The optional note an agent sends with a status; "" for none.

    Raises InvalidComment when it is too long."""
    return _trimmed(text, "A status message")


def activity_limit(limit: int | None) -> int:
    """How many of the newest entries to read: the default for None, capped
    at the maximum. Raises InvalidActivityLimit below 1."""
    if limit is None:
        return DEFAULT_ACTIVITY_LIMIT
    if limit < 1:
        raise InvalidActivityLimit("The limit must be at least 1.")
    return min(limit, MAX_ACTIVITY_LIMIT)

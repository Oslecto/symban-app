"""Answered approval requests, page by page (K67).

An agent that asked for approval reads the answers with
`list_waiting(state="answered")` and keeps the returned cursor; the server
keeps no "read" state. Pages go by the key (answered_at, id), so answers
given at the same instant never stall the paging.

`answered_at` is written before the answer commits, so like the changes
feed (domain/changes.py) the cursor only moves past answers older than the
settling window: delivery is at least once, readers dedupe by request id.
"""

import base64
import binascii
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from apps.tasks.domain.approvals import ApprovalOption
from apps.tasks.domain.changes import settled_count
from apps.tasks.domain.exceptions import InvalidWaitingQuery
from apps.tasks.domain.timeline import ActivityAuthor
from apps.workspaces.domain.entities import Person

DEFAULT_ANSWERED_LIMIT = 50
MAX_ANSWERED_LIMIT = 200
# Where a read with neither since nor cursor starts: before any answer.
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class AnsweredKey:
    """A position in the answers' order. Id 0 sorts before every request,
    so (since, 0) means "answered at `since` or later"."""

    answered_at: datetime
    id: int


def encode_cursor(key: AnsweredKey) -> str:
    """Opaque to agents: URL-safe base64 of {"t": iso, "id": n}, unpadded."""
    raw = json.dumps({"t": key.answered_at.isoformat(), "id": key.id}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> AnsweredKey:
    """Raises InvalidWaitingQuery for anything encode_cursor did not make."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode()))
        moment, request_id = datetime.fromisoformat(data["t"]), data["id"]
    except (binascii.Error, ValueError, TypeError, KeyError) as exc:
        raise InvalidWaitingQuery("Invalid cursor.") from exc
    # Ours always carry an offset and an integer id.
    if moment.tzinfo is None or type(request_id) is not int:
        raise InvalidWaitingQuery("Invalid cursor.")
    return AnsweredKey(moment, request_id)


def _since(since: str) -> datetime:
    try:
        moment = datetime.fromisoformat(since)
    except ValueError as exc:
        raise InvalidWaitingQuery("Invalid since.") from exc
    # A date with no offset is read as UTC, the zone the server answers in.
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def start_key(since: str | None, cursor: str | None) -> AnsweredKey:
    """Where a read starts: after the cursor's key, at `since`, or at the
    beginning. Raises InvalidWaitingQuery for both, or a bad one."""
    if since is not None and cursor is not None:
        raise InvalidWaitingQuery("Give since or cursor, not both.")
    if cursor is not None:
        return decode_cursor(cursor)
    if since is not None:
        return AnsweredKey(_since(since), 0)
    return AnsweredKey(EPOCH, 0)


def next_key(start: AnsweredKey, keys: Sequence[AnsweredKey], now: datetime) -> AnsweredKey:
    """The key the next read starts after: the last of the leading settled
    `keys` (in page order), or `start` when none is settled."""
    settled = settled_count([key.answered_at for key in keys], now)
    return keys[settled - 1] if settled else start


@dataclass(frozen=True)
class ApprovalDetails:
    """One approval request in any state, with who asked and who answered
    (`answered_by` None while open or superseded, or when the person or
    agent who answered was deleted since). `answered_at` None until it is
    answered."""

    id: int
    task_id: int
    task_key: str
    agent_id: int
    agent_name: str
    question: str
    action_label: str
    state: str
    answer: str
    answered_by: ActivityAuthor | None
    created_at: datetime
    answered_at: datetime | None
    # K269: what the agent offered (first = recommended) and which keys
    # an approval chose; empty for a request without options.
    options: tuple[ApprovalOption, ...] = ()
    multiple: bool = False
    choices: tuple[str, ...] = ()
    # K413: as WaitingRequest.to.
    to: Person | None = None


@dataclass(frozen=True)
class AnsweredTask:
    """An answered request with the task it was asked on."""

    board_id: int
    board_name: str
    task_id: int
    task_key: str
    task_title: str
    request: ApprovalDetails


@dataclass(frozen=True)
class AnsweredPage:
    """One page of answers. `cursor` is what to pass back; `has_more` says
    more answers after the last one returned are already there."""

    tasks: tuple[AnsweredTask, ...]
    cursor: str
    has_more: bool

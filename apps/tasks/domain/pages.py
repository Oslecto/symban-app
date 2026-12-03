"""Pages of `list_tasks` for agents (K69).

A page is read by task id (keyset), not by board position: a task moved
while an agent pages through the board is neither skipped nor repeated.
The cursor carries the last id read and the query it belongs to, so a
cursor handed out for one board or filter is refused on another. It is
opaque to agents; the encoding is ours to change.
"""

import base64
import binascii
import json
from dataclasses import asdict, dataclass

from apps.tasks.domain.exceptions import InvalidCursor
from apps.tasks.domain.filters import NO_FILTER, TaskFilter

# Inclusive bounds of a page size; the tool schema mirrors them.
MIN_PAGE_SIZE = 1
MAX_PAGE_SIZE = 200
# Page size when a cursor comes without a limit.
DEFAULT_PAGE_SIZE = 100


@dataclass(frozen=True)
class PageQuery:
    """What a cursor is valid for: the same board and filters."""

    board_id: int
    column_id: int | None
    include_archived: bool
    compact: bool
    top_level_only: bool = False
    # Sorted unique tag ids. () is no filter, including a cursor from before
    # tags existed.
    tag_ids: tuple[int, ...] = ()
    task_filter: TaskFilter = NO_FILTER
    # field_filters.filters_key of the card field filter (K276); "" is none.
    field_filter: str = ""


def encode_cursor(after_id: int, query: PageQuery) -> str:
    """The cursor of the page after the task `after_id`."""
    raw = json.dumps({"after": after_id, **asdict(query)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _cursor_tag_ids(raw: object) -> tuple[int, ...]:
    """A cursor from before tags has no tag_ids: that page was unfiltered.
    Ids are sorted like canonical_tag_ids, so the order in the cursor does
    not matter."""
    if type(raw) is not list or any(type(item) is not int for item in raw):
        raise InvalidCursor()
    return tuple(sorted(set(raw)))


def decode_cursor(cursor: str, query: PageQuery) -> int:
    """The last task id the previous page read. Raises InvalidCursor for a
    malformed cursor or one handed out for another board or filter."""
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        fields = json.loads(raw)
    except (binascii.Error, ValueError) as exc:  # UnicodeDecodeError is a ValueError.
        raise InvalidCursor() from exc
    if not isinstance(fields, dict):
        raise InvalidCursor()
    after_id = fields.pop("after", None)
    # A cursor handed out before K82 has no top_level_only: it was False.
    # Before K158 it has no tag_ids: the page was not filtered by tag.
    # Before K176 it has no task_filter: none of those filters was on.
    # Before K203.4 the task_filter has no person or text: they were off.
    # Before K276 it has no field_filter: no card field was filtered.
    fields.setdefault("top_level_only", False)
    fields.setdefault("field_filter", "")
    task_filter = fields.get("task_filter", {})
    if not isinstance(task_filter, dict):
        raise InvalidCursor()
    fields["task_filter"] = asdict(NO_FILTER) | task_filter
    fields["tag_ids"] = _cursor_tag_ids(fields.get("tag_ids", []))
    if type(after_id) is not int or fields != asdict(query):
        raise InvalidCursor()
    return after_id


@dataclass(frozen=True)
class TaskPage[T]:
    """One page of tasks and the cursor of the next, None on the last."""

    tasks: list[T]
    next_cursor: str | None

    @property
    def has_more(self) -> bool:
        return self.next_cursor is not None


def next_cursor(row_ids: list[int], size: int, query: PageQuery) -> str | None:
    """The cursor after a page read as `size + 1` rows (their ids, in
    order): the extra row only says that another page follows. None on the
    last page."""
    return encode_cursor(row_ids[size - 1], query) if len(row_ids) > size else None

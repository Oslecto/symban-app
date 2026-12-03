"""Per-board tags (K158). The UI calls them labels; this layer says tag.

Each rule's exception message is the MCP error key, except a control or
invisible character, which the design does not name.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from apps.agents.domain.text import has_control_or_invisible
from apps.tasks.domain.exceptions import (
    EmptyTagName,
    InvalidTagColor,
    InvalidTagName,
    TagNameTooLong,
)
from core.ids import parse_positive_id

# The Symban palette, in the order a new label picks a default colour.
# Stored and returned as these keys, never as hex.
PALETTE = (
    "violet",
    "red",
    "amber",
    "green",
    "teal",
    "blue",
    "indigo",
    "pink",
    "orange",
    "slate",
)
MAX_TAG_NAME_LENGTH = 32
MAX_TAGS_PER_BOARD = 50
MAX_TAGS_PER_TASK = 20

# What the colour picker says for each key ("Selected: Pink").
PALETTE_LABELS = {
    "violet": "Violet",
    "red": "Red",
    "amber": "Amber",
    "green": "Green",
    "teal": "Teal",
    "blue": "Blue",
    "indigo": "Indigo",
    "pink": "Pink",
    "orange": "Orange",
    "slate": "Slate",
}


@dataclass(frozen=True)
class TagData:
    """A tag as an agent reads it, without the board-only task count."""

    id: int
    name: str
    color: str


@dataclass(frozen=True)
class TagSummary:
    """One row of list_tags: the tag and how many tasks carry it."""

    id: int
    name: str
    color: str
    task_count: int


@dataclass(frozen=True)
class DeletedTag:
    """How many tasks lost the tag. The MCP call is the confirmation."""

    removed_from_tasks: int


def normalize_tag_name(name: str) -> str:
    """Trim the ends and collapse inner whitespace to single spaces.

    Raises EmptyTagName, TagNameTooLong or InvalidTagName.
    """
    normalized = " ".join(name.split())
    if not normalized:
        raise EmptyTagName()
    if len(normalized) > MAX_TAG_NAME_LENGTH:
        raise TagNameTooLong()
    if has_control_or_invisible(normalized):
        raise InvalidTagName()
    return normalized


def palette_color(color: str) -> str:
    """The palette key, compared ignoring case and surrounding spaces.

    Raises InvalidTagColor for anything else, including a hex colour.
    """
    key = color.strip().lower()
    if key not in PALETTE:
        raise InvalidTagColor()
    return key


def next_palette_color(used: Sequence[str]) -> str:
    """The first palette colour none of `used` has, starting at violet.

    When every colour is taken, violet again: colours may repeat.
    """
    taken = set(used)
    for key in PALETTE:
        if key not in taken:
            return key
    return PALETTE[0]


def canonical_tag_ids(tag_ids: Sequence[int] | None) -> tuple[int, ...]:
    """The OR filter, sorted and without duplicates. Empty means no filter,
    so a cursor does not care about the order the agent sent the ids in."""
    if not tag_ids:
        return ()
    return tuple(sorted(set(tag_ids)))


def parse_label_ids(values: Sequence[str]) -> tuple[int, ...]:
    """Positive ids from a board's `labels` query.

    `?labels=12,15` and repeated `labels=12&labels=15` both count. Blanks,
    words, zero and non-integers are ignored, so a shared or stale link
    cannot 500. Order is first-seen; `labels_on_board` puts them in board order.
    """
    found: list[int] = []
    seen: set[int] = set()
    for value in values:
        for part in value.split(","):
            number = parse_positive_id(part.strip())
            if number is None or number in seen:
                continue
            seen.add(number)
            found.append(number)
    return tuple(found)


def labels_on_board(requested: Sequence[int], board_ids: Sequence[int]) -> tuple[int, ...]:
    """The requested ids that belong to this board, in the board's order.

    An id from another board is dropped here, before anything looks up its
    name, so the filter cannot show it.
    """
    if not requested:
        return ()
    wanted = set(requested)
    return tuple(label_id for label_id in board_ids if label_id in wanted)


def matches_any_label(tag_ids: Iterable[int], selected: Iterable[int]) -> bool:
    """OR, the same rule as `list_tasks(tag_ids)`: a card matches when it
    carries any selected label. No selection matches every card."""
    if not selected:
        return True
    chosen = set(selected)
    return any(tag_id in chosen for tag_id in tag_ids)

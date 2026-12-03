"""Ticking a checklist item of a task description (K34): pure rules, shared
by the task modal's checkboxes and the MCP `set_checklist_item` tool through
the set_checklist_item use case.

The items are the ones `core.rich_text.checklist_items` finds, with the very
parser that renders the description, so an index means the same item on the
page and here (a `- [ ]` inside a code block is never one). core.rich_text is
pure (no Django, no I/O); it is the one place that knows the Markdown.
"""

import re
from dataclasses import dataclass

from apps.tasks.domain.exceptions import ChecklistItemChanged
from core.rich_text import checklist_items, markdown_to_plain

# The parser's line endings (CommonMark): the item's line is found by the
# same count, and the others are written back untouched.
LINE_ENDING = re.compile(r"(\r\n|\r|\n)")

MAX_LABEL_LENGTH = 80


@dataclass(frozen=True)
class ChecklistItemChange:
    """Set item number `item` (0-based, in document order) to `checked`.

    `item_text` is the item's raw text as the caller read it (what follows
    its `[ ] ` marker): the change only applies while the description still
    has that text there. `checked` is the final state, never "toggle", so a
    replay changes nothing.
    """

    item: int
    item_text: str
    checked: bool


def set_checklist_item(description: str, change: ChecklistItemChange) -> str:
    """`description` with that item's marker set to `[x]` or `[ ]`, and
    nothing else changed. The same text when the item is already so.

    Raises ChecklistItemChanged when there is no such item or its text
    differs: the caller read an older description, and writing would undo
    someone else's edit.
    """
    items = checklist_items(description)
    if not 0 <= change.item < len(items) or items[change.item].text != change.item_text:
        raise ChecklistItemChanged()
    found = items[change.item]
    if found.checked == change.checked:
        return description
    parts = LINE_ENDING.split(description)  # lines at even indexes, endings between
    line = parts[2 * found.line]
    mark = "x" if change.checked else " "
    parts[2 * found.line] = f"{line[: found.column]}{mark}{line[found.column + 1 :]}"
    return "".join(parts)


def item_label(text: str) -> str:
    """How the timeline and the modal name an item: its words without the
    Markdown, at most 80 characters (cut with "…")."""
    label = markdown_to_plain(text)
    if len(label) <= MAX_LABEL_LENGTH:
        return label
    return label[: MAX_LABEL_LENGTH - 1] + "…"

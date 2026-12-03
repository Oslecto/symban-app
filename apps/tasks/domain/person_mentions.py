"""A person's mentions (K115.5): the top bar's @ button and its panel.

An agent reads its mentions in its inbox (domain/inbox.py) and keeps its
own cursor (`since`). A person has no inbox call: the panel lists the
newest mentions of them across every board of the workspace, and opening
it moves the person's cursor (`Membership.mentions_seen_until`, a timeline
id) to the newest one it showed. What came after the cursor is "new".
"""

from dataclasses import dataclass
from datetime import datetime

from apps.tasks.domain.timeline import ActivityAuthor

# How many mentions the panel lists, newest first.
PANEL_LIMIT = 20


@dataclass(frozen=True)
class PersonMention:
    """One mention of the person: the entry that brought it, its task as
    it is now and the text as one line, each mention named as it is now."""

    entry_id: int
    task_id: int
    task_key: str
    task_title: str
    author: ActivityAuthor
    preview: str
    created_at: datetime
    new: bool


@dataclass(frozen=True)
class MentionsPanel:
    """The panel: the newest mentions, how many are new (all of them, not
    only the listed ones) and the newest id (0 with none), which opening
    the panel marks as seen."""

    items: tuple[PersonMention, ...]
    new_count: int
    newest_id: int


def is_unseen(entry_id: int, seen_until: int | None) -> bool:
    """Whether a mention came after the person's cursor; before the first
    look (None) every mention is."""
    return seen_until is None or entry_id > seen_until

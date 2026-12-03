"""What the open board tells the person about others' changes: what a
screen reader hears (K39) and which cards it outlines (K40).

The board's live region (#board-status) reads out up to two changes in
full, approval requests first (they ask for action), then in the order
they happened, and counts the rest: "… And 3 more changes."
"""

from collections.abc import Sequence
from dataclasses import dataclass

from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.changes import Change
from apps.tasks.domain.keys import display_title
from apps.tasks.domain.statuses import AgentStatus

SPOKEN_CHANGES = 2
MAX_TITLE = 60
# What changes the card itself, as the Design scoped K40; a comment or a
# status shows on the card's timeline, not as a new card.
_MARKED_KINDS = {ActivityKind.CREATED, ActivityKind.MOVED, ActivityKind.EDITED}

# {who} and {card} are filled for every kind; {column}, {assignee},
# {attachment} and {asked} come from the entry's payload (domain/activity.py).
_TEMPLATES = {
    ActivityKind.CREATED: "{who} created {card} in {column}.",
    ActivityKind.MOVED: "{who} moved {card} to {column}.",
    ActivityKind.EDITED: "{who} edited {card}.",
    ActivityKind.ASSIGNED: "{who} assigned {assignee} to {card}.",
    ActivityKind.UNASSIGNED: "{who} unassigned {assignee} from {card}.",
    ActivityKind.COMMENT: "{who} commented on {card}.",
    ActivityKind.APPROVAL_REQUESTED: "{who} asked {asked} to approve {card}.",
    ActivityKind.APPROVED: "{who} approved {card}.",
    ActivityKind.REPLIED: "{who} replied on {card}.",
    ActivityKind.ARCHIVED: "{who} archived {card}.",
    ActivityKind.UNARCHIVED: "{who} restored {card}.",
    ActivityKind.ATTACHED: "{who} attached {attachment} to {card}.",
    ActivityKind.ATTACHMENT_REMOVED: "{who} removed {attachment} from {card}.",
    ActivityKind.APPROVAL_WITHDRAWN: "{who} withdrew the approval request on {card}.",
}


def _card(change: Change) -> str:
    task = change.task
    title = display_title(task.key, task.title)
    if len(title) > MAX_TITLE:
        title = f"{title[:MAX_TITLE]}…"
    return f"{task.key} “{title}”"


def _status(change: Change, card: str) -> str:
    # The agent the status is about, which is not the author when the
    # system put it in error.
    payload = change.entry.payload
    agent = payload["agent"]["name"]
    if payload["to"] == AgentStatus.NONE:
        return f"{agent} cleared its status on {card}."
    return f"{agent} is now {payload['to']} on {card}."


def sentence(change: Change) -> str:
    """One change in full: who, what, which card (and where it went)."""
    entry = change.entry
    card = _card(change)
    if entry.kind == ActivityKind.STATUS_CHANGED:
        return _status(change, card)
    payload = entry.payload
    column = payload.get("to_column") or payload.get("column") or {}
    return _TEMPLATES[entry.kind].format(
        who=entry.author.name,
        card=card,
        column=column.get("name", ""),
        assignee=(payload.get("assignee") or {}).get("name", ""),
        attachment=(payload.get("attachment") or {}).get("name", ""),
        # K413: a request asked of one person names them.
        asked=(payload.get("to") or {}).get("name", "you"),
    )


def announcement(changes: Sequence[Change], total: int) -> str:
    """What the live region says about `changes` (oldest first), out of
    `total` changes by others: "" when there are none."""
    ordered = sorted(
        changes, key=lambda c: (c.entry.kind != ActivityKind.APPROVAL_REQUESTED, c.entry.id)
    )
    said = [sentence(change) for change in ordered[:SPOKEN_CHANGES]]
    more = total - len(said)
    if more > 0:
        said.append(f"And {more} more change{'' if more == 1 else 's'}.")
    return " ".join(said)


@dataclass(frozen=True)
class LiveChanges:
    """What others changed on a board: what the live region says since
    the last announcement, and the cards to outline since the last look."""

    announcement: str
    task_ids: tuple[int, ...] = ()


def changed_task_ids(changes: Sequence[Change]) -> tuple[int, ...]:
    """The cards the board outlines (K40): created, moved or edited in
    `changes`, once each, in the order they first changed. An archived card
    is not on the board."""
    marked = (
        change.task.id
        for change in changes
        if change.entry.kind in _MARKED_KINDS and not change.task.archived
    )
    return tuple(dict.fromkeys(marked))

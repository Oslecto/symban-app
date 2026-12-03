"""Subtasks (K54): a task may have a parent on its board, one level deep,
and a parent's progress is derived from its subtasks, never stored.

Done means "in the board's last column" (Pronto), archived or not: a card
can be archived after it was done. A subtask archived anywhere else was
dropped, so it leaves the total instead of holding the parent back. The
description's checklist (K34) is not progress.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from apps.tasks.domain.exceptions import (
    ParentArchived,
    ParentIsASubtask,
    ParentOnAnotherBoard,
    TaskCannotBeItsOwnParent,
    TaskHasSubtasks,
)


@dataclass(frozen=True)
class Subtask:
    """One subtask as its parent lists it. `waiting` is an open approval
    request on it; `done` is it being in the board's last column."""

    id: int
    key: str
    title: str
    column_id: int
    column_name: str
    archived: bool
    waiting: bool
    done: bool
    # Where its column sits on the board, left to right: the card lists the
    # subtasks nearest to done first.
    column_position: int = 0

    @property
    def cancelled(self) -> bool:
        return self.archived and not self.done

    @property
    def state(self) -> "SubtaskState":
        if self.done:
            return SubtaskState.DONE
        return SubtaskState.WAITING if self.waiting else SubtaskState.PENDING


@dataclass(frozen=True)
class Progress:
    done: int
    total: int
    waiting: int


@dataclass(frozen=True)
class ParentRef:
    """A subtask's parent, as the subtask shows it."""

    id: int
    key: str
    title: str
    column_id: int
    column_name: str


@dataclass(frozen=True)
class LinkEnd:
    """What the link rules need to know of one side. `id` is None for a
    task being created as a subtask."""

    id: int | None
    board_id: int
    parent_id: int | None
    has_subtasks: bool
    archived: bool


def progress(subtasks: Sequence[Subtask]) -> Progress | None:
    """The parent's progress; None for a task with no subtasks at all."""
    if not subtasks:
        return None
    live = [s for s in subtasks if not s.cancelled]
    return Progress(
        done=sum(s.done for s in live),
        total=len(live),
        waiting=sum(s.waiting and not s.done for s in live),
    )


def check_parent(child: LinkEnd, parent: LinkEnd) -> None:
    """Raises the InvalidTaskParent that `parent` breaks as `child`'s
    parent: itself, another board, a subtask itself, a child that has
    subtasks of its own (one level deep), or an archived parent (K54.2).
    An archived child may be linked: it stays archived."""
    if child.id is not None and child.id == parent.id:
        raise TaskCannotBeItsOwnParent()
    if child.board_id != parent.board_id:
        raise ParentOnAnotherBoard()
    if parent.parent_id is not None:
        raise ParentIsASubtask()
    if child.has_subtasks:
        raise TaskHasSubtasks()
    if parent.archived:
        raise ParentArchived()


class SubtaskState(StrEnum):
    """How a subtask shows on its parent: icon ✓/!/○ and bar segment."""

    DONE = "done"
    WAITING = "waiting"
    PENDING = "pending"


# Up to this many subtasks the bar has one segment each; past it, at 260px a
# segment would be under 10px, so the bar becomes one continuous strip.
MAX_SEGMENTS = 10
# The parent card lists at most this many subtasks; "Show all" opens the rest.
CARD_ROWS = 5


@dataclass(frozen=True)
class ProgressBar:
    """Either `segments` (one state per subtask, done → waiting → pending),
    or, past MAX_SEGMENTS, a continuous bar of `done_percent` then
    `waiting_percent`."""

    segments: tuple[SubtaskState, ...]
    done_percent: float
    waiting_percent: float


@dataclass(frozen=True)
class CardList:
    """What the parent card lists: `rows`, and past CARD_ROWS a summary of
    the rest and "Show all `total`"."""

    rows: tuple[Subtask, ...]
    done_hidden: int
    more_not_done: int
    total: int

    @property
    def show_all(self) -> bool:
        return bool(self.done_hidden or self.more_not_done)

    @property
    def summary(self) -> str:
        parts = []
        if self.done_hidden:
            parts.append(f"{self.done_hidden} done")
        if self.more_not_done:
            parts.append(f"{self.more_not_done} more not done")
        return " · ".join(parts)


def _live(subtasks: Sequence[Subtask]) -> list[Subtask]:
    return [s for s in subtasks if not s.cancelled]


_STATE_ORDER = {SubtaskState.DONE: 0, SubtaskState.WAITING: 1, SubtaskState.PENDING: 2}


def progress_bar(subtasks: Sequence[Subtask]) -> ProgressBar:
    live = _live(subtasks)
    if len(live) <= MAX_SEGMENTS:
        states = sorted((s.state for s in live), key=_STATE_ORDER.__getitem__)
        return ProgressBar(tuple(states), 0, 0)
    done = sum(s.state is SubtaskState.DONE for s in live)
    waiting = sum(s.state is SubtaskState.WAITING for s in live)
    return ProgressBar((), done * 100 / len(live), waiting * 100 / len(live))


def _urgency(subtask: Subtask) -> tuple[int, int, int]:
    # Waiting on you first, then the nearest to done (rightmost column), done last.
    rank = {SubtaskState.WAITING: 0, SubtaskState.PENDING: 1, SubtaskState.DONE: 2}
    return rank[subtask.state], -subtask.column_position, subtask.id


def card_list(subtasks: Sequence[Subtask]) -> CardList:
    live = sorted(_live(subtasks), key=_urgency)
    if len(live) <= CARD_ROWS:
        return CardList(tuple(live), 0, 0, len(live))
    not_done = [s for s in live if not s.done]
    rows = not_done[:CARD_ROWS]
    done = len(live) - len(not_done)
    return CardList(tuple(rows), done, len(not_done) - len(rows), len(live))


def progress_sentence(progress: Progress) -> str:
    """The progress as a screen reader reads it."""
    waiting = f", {progress.waiting} waiting on you" if progress.waiting else ""
    return f"Subtasks: {progress.done} of {progress.total} done{waiting}."


def folded_note(count: int) -> str:
    """Under the last column: its done subtasks show inside their parents."""
    if count == 1:
        return "1 done subtask is grouped under its parent card."
    return f"{count} done subtasks are grouped under their parent cards."


def _not_done_note(going: int, not_done: int) -> str:
    if going == 1:
        return "It is not done." if not_done else "It is done."
    if not_done == 0:
        return "All of them are done."
    return f"{not_done} of them {'is' if not_done == 1 else 'are'} not done."


def archive_confirmation(subtasks: Sequence[Subtask]) -> str | None:
    """What a person confirms before archiving a parent (K54.2): its
    subtasks not archived yet go with it. None when none would."""
    going = [s for s in subtasks if not s.archived]
    if not going:
        return None
    not_done = sum(not s.done for s in going)
    noun = "subtask" if len(going) == 1 else "subtasks"
    note = _not_done_note(len(going), not_done)
    return f"Archive this task and its {len(going)} {noun}? {note}"


@dataclass(frozen=True)
class SubtaskGroup:
    """One group of the parent modal's list. A flat list (up to
    MAX_SEGMENTS subtasks) is one group with no title."""

    title: str
    rows: tuple[Subtask, ...]
    collapsed: bool


@dataclass(frozen=True)
class ParentOption:
    """A task of the board as the Parent picker weighs it."""

    id: int
    title: str
    is_subtask: bool = False
    archived: bool = False


def modal_groups(subtasks: Sequence[Subtask]) -> tuple[SubtaskGroup, ...]:
    """The parent modal's list (K54, comment 835): up to MAX_SEGMENTS
    subtasks flat, in creation order; past that, "Waiting on you", then one
    group per column from the nearest to done to the farthest, then "Done",
    collapsed."""
    live = sorted(_live(subtasks), key=lambda s: s.id)
    if len(live) <= MAX_SEGMENTS:
        return (SubtaskGroup("", tuple(live), collapsed=False),)
    groups = [SubtaskGroup("Waiting on you", _with(live, SubtaskState.WAITING), False)]
    pending = [s for s in live if s.state is SubtaskState.PENDING]
    for position in sorted({s.column_position for s in pending}, reverse=True):
        rows = tuple(s for s in pending if s.column_position == position)
        groups.append(SubtaskGroup(rows[0].column_name, rows, collapsed=False))
    groups.append(SubtaskGroup("Done", _with(live, SubtaskState.DONE), collapsed=True))
    return tuple(group for group in groups if group.rows)


def _with(subtasks: Sequence[Subtask], state: SubtaskState) -> tuple[Subtask, ...]:
    return tuple(s for s in subtasks if s.state is state)


def offers_move_to_done(current: Progress | None, *, done: bool) -> bool:
    """ "Move to <last column>": every live subtask done, the parent not."""
    return bool(current and current.total and current.done == current.total and not done)


def parent_options(task_id: int, board: Sequence[ParentOption]) -> list[ParentOption]:
    """The tasks the Parent picker offers: the board's tasks on the board
    that are not subtasks, the task itself left out (check_parent's rules
    as a list; the link still goes through them)."""
    return [o for o in board if o.id != task_id and not o.is_subtask and not o.archived]


def is_top_level(parent_id: int | None) -> bool:
    """K82: what "Hide subtasks" on the board and list_tasks(top_level_only)
    keep: a task with no parent, a feature (parent card) or a standalone
    card."""
    return parent_id is None


def hidden_note(count: int) -> str:
    """K82: how many subtasks "Hide subtasks" hides, in a column or on the
    board."""
    return f"{count} subtask{'' if count == 1 else 's'} hidden"

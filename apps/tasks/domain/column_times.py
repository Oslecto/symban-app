"""Time in each column (K407): how long cards stay in each column of a
board, to find where the work stops. Spec: K407 comment 22816 (Design),
defaults approved by the owner in request 497.

A passage is a card's stay in one column, rebuilt from the card's column
events in order (`created_at`, then id):

- `created`(column) opens one; `unarchived`(column) opens one;
- `moved`(from → to) closes the open one in `from` and opens one in `to`
  at the same instant (remove_column records the same `moved`);
- `archived` closes the open one and opens nothing.

Going back to a column is a new passage; a skipped column has none; a
reorder inside a column is not an event. When the history does not add
up (a move from a column the card was not in, a card with no `created`,
an opening with a passage still open), the passage with no known entry is
dropped and the new one opens normally.

A closed passage counts in the period by its exit; its entry may be
earlier. Passages under a minute are dropped (a drag corrected at once).
Wall-clock time. Percentiles are nearest-rank. The last column has no
numbers (the time there is until archiving, not work): only what is in it
now. The bottleneck is the middle column (neither the first, the entry
queue, nor the last) with the highest median among those with at least 5
passages in the period; a tie goes to the earlier column.
"""

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from apps.tasks.domain.activity import ActivityKind

MIN_PASSAGE = timedelta(minutes=1)
# Fewer passages than this: the numbers show, the column is not ranked.
RANKED_PASSAGES = 5
COLUMN_EVENT_KINDS = (
    ActivityKind.CREATED.value,
    ActivityKind.MOVED.value,
    ActivityKind.ARCHIVED.value,
    ActivityKind.UNARCHIVED.value,
)


@dataclass(frozen=True)
class ColumnEvent:
    """A column event of a card. `column_id`: the column a `created`,
    `unarchived` or `moved` opens a passage in, or the one an `archived`
    closes it in. `from_column_id`: the column a `moved` left."""

    task_id: int
    board_id: int
    task_key: str
    kind: str
    at: datetime
    column_id: int | None
    from_column_id: int | None = None


@dataclass(frozen=True)
class Passage:
    task_id: int
    task_key: str
    column_id: int
    entered: datetime
    # None while the card is still in the column.
    left: datetime | None


@dataclass(frozen=True)
class StageStats:
    """The closed passages of the period. None numbers when there is none."""

    passages: int
    median_seconds: int | None
    p90_seconds: int | None
    mean_seconds: int | None


@dataclass(frozen=True)
class OldestCard:
    task_id: int
    key: str
    age_seconds: int


@dataclass(frozen=True)
class StageNow:
    """The cards in the column now: how many, their median age, the one
    there the longest, and whether it passed the column's p90 (only for a
    column with enough passages to rank)."""

    count: int
    median_age_seconds: int | None
    oldest: OldestCard | None
    over_p90: bool


@dataclass(frozen=True)
class Stage:
    column_id: int
    column_name: str
    # None for the board's last column.
    stats: StageStats | None
    now: StageNow


@dataclass(frozen=True)
class ColumnTimes:
    stages: tuple[Stage, ...]
    bottleneck_column_id: int | None


def _closes(event: ColumnEvent) -> int | None:
    """The column whose passage the event closes, if it closes one."""
    if event.kind == ActivityKind.MOVED.value:
        return event.from_column_id
    if event.kind == ActivityKind.ARCHIVED.value:
        return event.column_id
    return None


def passages(events: Iterable[ColumnEvent]) -> list[Passage]:
    """Every passage the events describe, the open ones last. `events`:
    each card's column events in order (others may come in between)."""
    opened: dict[int, Passage] = {}
    closed: list[Passage] = []
    for event in events:
        current = opened.pop(event.task_id, None)
        closes = _closes(event)
        if current is not None and closes is not None and current.column_id == closes:
            closed.append(replace(current, left=event.at))
        if event.kind != ActivityKind.ARCHIVED.value and event.column_id is not None:
            opened[event.task_id] = Passage(
                event.task_id, event.task_key, event.column_id, event.at, None
            )
    return closed + list(opened.values())


def nearest_rank(values: Sequence[int], percent: int) -> int:
    """The `percent` percentile of sorted `values`, nearest-rank: the
    median of an even count is the lower middle one."""
    return values[max(1, math.ceil(percent * len(values) / 100)) - 1]


def _seconds(span: timedelta) -> int:
    return int(span.total_seconds())


def _stats(durations: list[int]) -> StageStats:
    if not durations:
        return StageStats(0, None, None, None)
    ordered = sorted(durations)
    return StageStats(
        passages=len(ordered),
        median_seconds=nearest_rank(ordered, 50),
        p90_seconds=nearest_rank(ordered, 90),
        mean_seconds=round(sum(ordered) / len(ordered)),
    )


def _ranked(stats: StageStats) -> bool:
    return stats.passages >= RANKED_PASSAGES


def _now(open_passages: list[Passage], now: datetime, stats: StageStats | None) -> StageNow:
    if not open_passages:
        return StageNow(0, None, None, over_p90=False)
    oldest = min(open_passages, key=lambda one: one.entered)
    age = _seconds(now - oldest.entered)
    ages = sorted(_seconds(now - one.entered) for one in open_passages)
    p90 = stats.p90_seconds if stats is not None and _ranked(stats) else None
    return StageNow(
        count=len(open_passages),
        median_age_seconds=nearest_rank(ages, 50),
        oldest=OldestCard(oldest.task_id, oldest.task_key, age),
        over_p90=p90 is not None and age > p90,
    )


def _bottleneck(stages: Sequence[Stage]) -> int | None:
    ranked = [
        (one.stats.median_seconds or 0, -index, one.column_id)
        for index, one in enumerate(stages[1:-1])
        if one.stats is not None and _ranked(one.stats)
    ]
    # Highest median; on a tie, the earlier column (-index).
    return max(ranked)[2] if ranked else None


def column_times(
    columns: Sequence[tuple[int, str]],
    events: Iterable[ColumnEvent],
    *,
    start: datetime,
    now: datetime,
) -> ColumnTimes:
    """The time in each of a board's `columns` ((id, name), in board order)
    over the period from `start` until `now`. `events`: the board's column
    events of the period, after each card's last one before it."""
    durations: dict[int, list[int]] = defaultdict(list)
    open_now: dict[int, list[Passage]] = defaultdict(list)
    for passage in passages(events):
        if passage.left is None:
            open_now[passage.column_id].append(passage)
        elif passage.left >= start and passage.left - passage.entered >= MIN_PASSAGE:
            durations[passage.column_id].append(_seconds(passage.left - passage.entered))
    last = len(columns) - 1
    stages = []
    for index, (column_id, name) in enumerate(columns):
        stats = None if index == last else _stats(durations[column_id])
        stages.append(Stage(column_id, name, stats, _now(open_now[column_id], now, stats)))
    return ColumnTimes(tuple(stages), _bottleneck(stages))

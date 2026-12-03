"""The Reports page's "By column" view (K407.2) as the template draws it:
one board's columns in board order with their time (domain/column_times),
the bar of each, the durations as people read them and the link to the
oldest card. Presentation only; the numbers are column_times'. Spec: K407
comment 22816 and its prototype."""

from dataclasses import dataclass
from enum import StrEnum

from apps.boards.domain.links import board_path, card_path
from apps.tasks.domain.column_times import RANKED_PASSAGES, Stage
from apps.tasks.domain.work_reports import BoardReport

_HOUR = 3600
# Under this many hours a duration reads in hours, from it on in days.
_DAYS_FROM_HOURS = 48


def duration(seconds: int | None) -> str:
    """A duration as the page shows it: minutes under an hour (at least 1),
    hours under 48, then days; one decimal under 10. "—" for none."""
    if seconds is None:
        return "—"
    if seconds < _HOUR:
        return f"{max(1, round(seconds / 60))} min"
    hours = seconds / _HOUR
    if hours < _DAYS_FROM_HOURS:
        return f"{_short(hours)} h"
    return f"{_short(hours / 24)} d"


def _short(value: float) -> str:
    if value >= 10:
        return str(round(value))
    return f"{value:.1f}".removesuffix(".0")


class StageRole(StrEnum):
    # The entry queue: shown, never the bottleneck.
    FIRST = "first"
    MIDDLE = "middle"
    # Delivered: no numbers, only what is in it now.
    LAST = "last"


@dataclass(frozen=True)
class StageRow:
    stage: Stage
    role: StageRole
    bottleneck: bool
    # Fewer passages than RANKED_PASSAGES: "Not enough data" (middle only).
    enough_data: bool
    median: str
    p90: str
    mean: str
    # Where the median bar ends and the dotted line to p90 ends, in % of the
    # bar's width; None when there is nothing to draw.
    median_at: float | None
    p90_at: float | None
    now_median_age: str
    oldest_age: str
    oldest_url: str | None


@dataclass(frozen=True)
class ColumnsView:
    board: BoardReport
    url: str
    rows: tuple[StageRow, ...]
    bottleneck: StageRow | None


def _role(index: int, count: int) -> StageRole:
    if index == count - 1:
        return StageRole.LAST
    return StageRole.FIRST if index == 0 else StageRole.MIDDLE


def _scale(stages: tuple[Stage, ...]) -> int | None:
    """The bars' full width: the longest p90 of the middle columns, so the
    entry queue (often far longer) does not flatten them; it is clipped
    instead. The first column's own p90 when no middle column has one."""
    middle = [s.stats.p90_seconds for s in stages[1:-1] if s.stats and s.stats.p90_seconds]
    if middle:
        return max(middle)
    first = stages[0].stats if stages else None
    return first.p90_seconds if first and first.p90_seconds else None


def _at(seconds: int | None, scale: int | None) -> float | None:
    if seconds is None or not scale:
        return None
    return round(min(100.0, seconds / scale * 100), 2)


def _row(board: BoardReport, stage: Stage, role: StageRole, scale: int | None) -> StageRow:
    stats, now = stage.stats, stage.now
    oldest = now.oldest
    return StageRow(
        stage=stage,
        role=role,
        bottleneck=stage.column_id == board.bottleneck_column_id,
        enough_data=stats is not None and stats.passages >= RANKED_PASSAGES,
        median=duration(stats.median_seconds if stats else None),
        p90=duration(stats.p90_seconds if stats else None),
        mean=duration(stats.mean_seconds if stats else None),
        median_at=_at(stats.median_seconds if stats else None, scale),
        p90_at=_at(stats.p90_seconds if stats else None, scale),
        now_median_age=duration(now.median_age_seconds),
        oldest_age=duration(oldest.age_seconds if oldest else None),
        # The slug is decoration (K345): the key alone names the card.
        oldest_url=card_path(board.id, board.name, oldest.task_id, oldest.key, "")
        if oldest
        else None,
    )


def columns_view(board: BoardReport) -> ColumnsView:
    """`board`'s columns as the "By column" view shows them."""
    scale = _scale(board.stages)
    count = len(board.stages)
    rows = tuple(
        _row(board, stage, _role(index, count), scale) for index, stage in enumerate(board.stages)
    )
    return ColumnsView(
        board=board,
        url=board_path(board.id, board.name),
        rows=rows,
        bottleneck=next((row for row in rows if row.bottleneck), None),
    )

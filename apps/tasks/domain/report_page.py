"""The Reports page (K400.2) as the template draws it: the work report's
rows with their per-day bars, one small SVG chart per row, drawn on the
server from the day counts so the page needs no script, and each board's
link. Presentation only; the numbers are work_reports'."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from apps.boards.domain.links import board_path
from apps.tasks.domain.column_page import ColumnsView, columns_view
from apps.tasks.domain.work_reports import (
    BoardReport,
    ContributorBoard,
    ContributorReport,
    DayCount,
    WorkReport,
)

SPARK_WIDTH = 120
SPARK_HEIGHT = 24
# Past this many days the bars are thin: a thinner gap and square corners.
_DENSE_DAYS = 30


@dataclass(frozen=True)
class Bar:
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class Spark:
    bars: tuple[Bar, ...]
    # What a screen reader says instead of the drawing.
    label: str
    dense: bool
    width: int = SPARK_WIDTH
    height: int = SPARK_HEIGHT


def spark(what: str, days: Sequence[DayCount]) -> Spark:
    """`what` per day (e.g. "Delivered"), one bar per day, the tallest day
    as high as the chart; a day with nothing has no bar."""
    dense = len(days) > _DENSE_DAYS
    step = SPARK_WIDTH / len(days)
    gap = 0.5 if dense else 2.0
    most = max((day.count for day in days), default=0)
    bars = []
    for index, day in enumerate(days):
        if not day.count:
            continue
        height = round(max(2.0, day.count / most * (SPARK_HEIGHT - 2)), 2)
        bars.append(
            Bar(
                x=round(index * step + gap / 2, 2),
                y=round(SPARK_HEIGHT - height, 2),
                width=round(max(0.6, step - gap), 2),
                height=height,
            )
        )
    total = sum(day.count for day in days)
    label = f"{what} per day over {len(days)} days: {total} in all, at most {most} in a day"
    return Spark(bars=tuple(bars), label=label, dense=dense)


class Grouping(StrEnum):
    PEOPLE = "people"
    BOARDS = "boards"
    # K407.2: one board's time in each column.
    COLUMNS = "columns"


@dataclass(frozen=True)
class BoardRow:
    board: BoardReport
    url: str
    delivered: Spark
    worked: Spark


@dataclass(frozen=True)
class PersonBoardRow:
    board: ContributorBoard
    url: str
    private: bool


@dataclass(frozen=True)
class PersonRow:
    person: ContributorReport
    delivered: Spark
    worked: Spark
    boards: tuple[PersonBoardRow, ...]


@dataclass(frozen=True)
class ReportPage:
    report: WorkReport
    grouping: Grouping
    boards: tuple[BoardRow, ...]
    people: tuple[PersonRow, ...]
    # By column (K407.2): the board shown, if the scope has one.
    columns: ColumnsView | None = None


def report_page(
    report: WorkReport, grouping: Grouping, columns_of: BoardReport | None = None
) -> ReportPage:
    """The rows of the grouping shown: by board, by person or, for
    `columns_of` (with its stages), by column; never two of them."""
    if grouping is Grouping.COLUMNS:
        columns = None if columns_of is None else columns_view(columns_of)
        return ReportPage(report=report, grouping=grouping, boards=(), people=(), columns=columns)
    boards: tuple[BoardRow, ...] = ()
    people: tuple[PersonRow, ...] = ()
    if grouping is Grouping.BOARDS:
        boards = tuple(
            BoardRow(
                board=board,
                url=board_path(board.id, board.name),
                delivered=spark("Delivered", board.delivered_by_day),
                worked=spark("Worked", board.worked_by_day),
            )
            for board in report.boards
        )
    else:
        private = {board.id: board.private for board in report.boards}
        people = tuple(
            PersonRow(
                person=person,
                delivered=spark("Delivered", person.delivered_by_day),
                worked=spark("Worked", person.worked_by_day),
                boards=tuple(
                    PersonBoardRow(
                        board=line, url=board_path(line.id, line.name), private=private[line.id]
                    )
                    for line in person.boards
                ),
            )
            for person in report.contributors
        )
    return ReportPage(report=report, grouping=grouping, boards=boards, people=people)

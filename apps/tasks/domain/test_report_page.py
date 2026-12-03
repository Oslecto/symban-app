from datetime import UTC, date, datetime, timedelta

import pytest

from apps.tasks.domain.column_page import columns_view
from apps.tasks.domain.report_page import (
    Bar,
    BoardRow,
    Grouping,
    PersonBoardRow,
    report_page,
    spark,
)
from apps.tasks.domain.work_reports import (
    BoardReport,
    ContributorBoard,
    ContributorKind,
    ContributorReport,
    DayCount,
    Totals,
    WorkReport,
    period,
)


def days(*counts: int) -> tuple[DayCount, ...]:
    first = date(2026, 11, 21)
    return tuple(DayCount(first + timedelta(days=i), count) for i, count in enumerate(counts))


@pytest.mark.unit
class TestSpark:
    def test_one_bar_per_day_with_something_the_tallest_full_height(self) -> None:
        chart = spark("Delivered", days(0, 2, 0, 0, 0, 0, 4))

        # 7 days on 120 px: a step of 17.14, a gap of 2.
        assert chart.bars == (
            Bar(x=18.14, y=13.0, width=15.14, height=11.0),
            Bar(x=103.86, y=2.0, width=15.14, height=22.0),
        )
        assert chart.dense is False

    def test_a_small_day_stays_visible(self) -> None:
        chart = spark("Worked", days(1, 100, 0, 0, 0, 0, 0))

        assert chart.bars[0].height == 2.0

    def test_the_label_says_what_the_drawing_shows(self) -> None:
        chart = spark("Worked", days(0, 2, 0, 0, 1, 0, 4))

        assert chart.label == "Worked per day over 7 days: 7 in all, at most 4 in a day"

    def test_nothing_draws_no_bar(self) -> None:
        chart = spark("Delivered", days(0, 0, 0, 0, 0, 0, 0))

        assert chart.bars == ()
        assert chart.label == "Delivered per day over 7 days: 0 in all, at most 0 in a day"

    def test_90_days_are_thin_bars(self) -> None:
        chart = spark("Delivered", days(*([1] * 90)))

        assert chart.dense is True
        assert chart.bars[0] == Bar(x=0.25, y=2.0, width=0.83, height=22.0)


def _report() -> WorkReport:
    span = period(7, datetime(2026, 11, 27, 15, 0, tzinfo=UTC))
    board = BoardReport(
        id=1,
        name="Symban",
        private=True,
        done_column_id=3,
        done_column_name="Done",
        delivered=2,
        created=1,
        worked=3,
        in_progress_now=1,
        in_progress_quiet=0,
        waiting_now=0,
        delivered_by_day=days(0, 0, 0, 0, 0, 0, 2),
        worked_by_day=days(0, 0, 0, 0, 0, 1, 3),
    )
    person = ContributorReport(
        kind=ContributorKind.PERSON,
        id=5,
        name="Ana",
        delivered=2,
        worked=3,
        delivered_by_day=days(0, 0, 0, 0, 0, 0, 2),
        worked_by_day=days(0, 0, 0, 0, 0, 1, 3),
        boards=(ContributorBoard(id=1, name="Symban", delivered=2, worked=3),),
    )
    totals = Totals(
        delivered=2, created=1, worked=3, in_progress_now=1, in_progress_quiet=0, waiting_now=0
    )
    return WorkReport(period=span, totals=totals, boards=(board,), contributors=(person,))


@pytest.mark.unit
class TestReportPage:
    def test_by_person_rows_with_their_bars_and_board_links(self) -> None:
        report = _report()

        page = report_page(report, Grouping.PEOPLE)

        assert page.boards == ()
        (row,) = page.people
        assert row.person == report.contributors[0]
        assert row.delivered == spark("Delivered", report.contributors[0].delivered_by_day)
        assert row.worked == spark("Worked", report.contributors[0].worked_by_day)
        assert row.boards == (
            PersonBoardRow(
                board=report.contributors[0].boards[0], url="/b/1-symban/", private=True
            ),
        )

    def test_by_board_rows_with_their_bars_and_links(self) -> None:
        report = _report()

        page = report_page(report, Grouping.BOARDS)

        assert page.people == ()
        assert page.boards == (
            BoardRow(
                board=report.boards[0],
                url="/b/1-symban/",
                delivered=spark("Delivered", report.boards[0].delivered_by_day),
                worked=spark("Worked", report.boards[0].worked_by_day),
            ),
        )
        assert (page.report, page.grouping) == (report, Grouping.BOARDS)

    def test_by_column_shows_the_chosen_boards_columns_only(self) -> None:
        report = _report()

        page = report_page(report, Grouping.COLUMNS, report.boards[0])

        assert (page.boards, page.people) == ((), ())
        assert page.columns == columns_view(report.boards[0])

    def test_by_column_with_no_board_in_the_scope(self) -> None:
        page = report_page(_report(), Grouping.COLUMNS)

        assert (page.boards, page.people, page.columns) == ((), (), None)

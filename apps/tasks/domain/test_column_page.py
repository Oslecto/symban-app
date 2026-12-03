from dataclasses import replace

import pytest

from apps.tasks.domain.column_page import StageRole, columns_view, duration
from apps.tasks.domain.column_times import OldestCard, Stage, StageNow, StageStats
from apps.tasks.domain.work_reports import BoardReport

HOUR = 3600
NOBODY = StageNow(0, None, None, over_p90=False)


def board(*stages: Stage, bottleneck: int | None = None) -> BoardReport:
    return BoardReport(
        id=1,
        name="Plans",
        private=False,
        done_column_id=stages[-1].column_id,
        done_column_name=stages[-1].column_name,
        delivered=0,
        created=0,
        worked=0,
        in_progress_now=0,
        in_progress_quiet=0,
        waiting_now=0,
        delivered_by_day=(),
        worked_by_day=(),
        stages=stages,
        bottleneck_column_id=bottleneck,
    )


def stage(column: int, passages: int, median: int, p90: int, now: StageNow = NOBODY) -> Stage:
    return Stage(column, f"C{column}", StageStats(passages, median, p90, median), now)


DONE = Stage(9, "Done", None, NOBODY)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("seconds", "shown"),
    [
        (None, "—"),
        (10, "1 min"),
        (90, "2 min"),
        (59 * 60, "59 min"),
        (HOUR, "1 h"),
        (int(7.5 * HOUR), "7.5 h"),
        (11 * HOUR, "11 h"),
        (47 * HOUR, "47 h"),
        (48 * HOUR, "2 d"),
        (int(2.2 * 24 * HOUR), "2.2 d"),
        (61 * 24 * HOUR, "61 d"),
    ],
)
def test_durations_read_in_minutes_hours_or_days(seconds: int | None, shown: str) -> None:
    assert duration(seconds) == shown


@pytest.mark.unit
def test_each_column_with_its_role_numbers_and_bar() -> None:
    oldest = OldestCard(1640, "K398", 3 * 24 * HOUR)
    view = columns_view(
        board(
            stage(1, 9, 40 * HOUR, 200 * HOUR),
            stage(2, 6, 2 * HOUR, 5 * HOUR),
            stage(3, 7, 4 * HOUR, 10 * HOUR, StageNow(2, HOUR, oldest, over_p90=True)),
            DONE,
            bottleneck=3,
        )
    )

    assert [row.role for row in view.rows] == [
        StageRole.FIRST,
        StageRole.MIDDLE,
        StageRole.MIDDLE,
        StageRole.LAST,
    ]
    first, doing, review, done = view.rows
    # The middle columns' longest p90 is the full width; the first is clipped.
    assert (first.median_at, first.p90_at) == (100.0, 100.0)
    assert (doing.median_at, doing.p90_at) == (20.0, 50.0)
    assert (review.median_at, review.p90_at) == (40.0, 100.0)
    assert (done.median_at, done.p90_at, done.median) == (None, None, "—")
    assert (review.median, review.p90, review.mean) == ("4 h", "10 h", "4 h")
    assert (review.now_median_age, review.oldest_age) == ("1 h", "3 d")
    assert review.oldest_url == "/b/1-plans/t/1640-k398/"
    assert doing.oldest_url is None
    assert view.bottleneck is review
    assert [row.bottleneck for row in view.rows] == [False, False, True, False]
    assert view.url == "/b/1-plans/"


@pytest.mark.unit
def test_under_five_passages_is_not_enough_data() -> None:
    view = columns_view(board(stage(1, 0, 0, 0), stage(2, 4, HOUR, HOUR), stage(3, 5, 1, 1), DONE))

    assert [row.enough_data for row in view.rows] == [False, False, True, False]
    assert view.bottleneck is None


@pytest.mark.unit
def test_with_no_middle_numbers_the_first_column_sets_the_scale() -> None:
    empty = Stage(2, "Doing", StageStats(0, None, None, None), NOBODY)

    first, doing, _ = columns_view(board(stage(1, 3, HOUR, 4 * HOUR), empty, DONE)).rows

    assert (first.median_at, first.p90_at) == (25.0, 100.0)
    assert (doing.median_at, doing.p90_at, doing.median) == (None, None, "—")


@pytest.mark.unit
def test_nothing_to_draw_anywhere() -> None:
    empty = Stage(1, "To do", StageStats(0, None, None, None), NOBODY)

    rows = columns_view(board(empty, replace(empty, column_id=2), DONE)).rows

    assert [(row.median_at, row.p90_at) for row in rows] == [(None, None)] * 3


@pytest.mark.unit
def test_a_board_with_one_column_has_only_the_last() -> None:
    assert [row.role for row in columns_view(board(DONE)).rows] == [StageRole.LAST]


@pytest.mark.unit
def test_a_board_without_stages_has_no_rows() -> None:
    view = columns_view(replace(board(DONE), stages=()))

    assert (view.rows, view.bottleneck) == ((), None)

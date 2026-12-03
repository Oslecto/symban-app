from datetime import UTC, datetime, timedelta

import pytest

from apps.tasks.domain.column_times import (
    ColumnEvent,
    ColumnTimes,
    OldestCard,
    Passage,
    Stage,
    StageNow,
    StageStats,
    column_times,
    nearest_rank,
    passages,
)

BACKLOG, DOING, REVIEW, DONE = 1, 2, 3, 4
COLUMNS = ((BACKLOG, "Backlog"), (DOING, "Doing"), (REVIEW, "Review"), (DONE, "Done"))
START = datetime(2026, 11, 20, 3, 0, tzinfo=UTC)
NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
HOUR = 3600


def h(hours: float) -> datetime:
    """`hours` after the period's start (negative: before it)."""
    return START + timedelta(hours=hours)


def created(task: int, column: int, when: datetime) -> ColumnEvent:
    return ColumnEvent(task, 1, f"K{task}", "created", when, column)


def moved(task: int, frm: int, to: int, when: datetime) -> ColumnEvent:
    return ColumnEvent(task, 1, f"K{task}", "moved", when, to, frm)


def archived(task: int, column: int, when: datetime) -> ColumnEvent:
    return ColumnEvent(task, 1, f"K{task}", "archived", when, column)


def unarchived(task: int, column: int, when: datetime) -> ColumnEvent:
    return ColumnEvent(task, 1, f"K{task}", "unarchived", when, column)


def times(events: list[ColumnEvent], columns: tuple[tuple[int, str], ...] = COLUMNS) -> ColumnTimes:
    return column_times(columns, events, start=START, now=NOW)


def stage(result: ColumnTimes, column: int) -> Stage:
    return next(one for one in result.stages if one.column_id == column)


@pytest.mark.unit
def test_a_move_closes_the_from_column_and_opens_the_to_column() -> None:
    events = [created(7, BACKLOG, h(0)), moved(7, BACKLOG, DOING, h(2))]

    assert passages(events) == [
        Passage(7, "K7", BACKLOG, h(0), h(2)),
        Passage(7, "K7", DOING, h(2), None),
    ]


@pytest.mark.unit
def test_going_back_to_a_column_is_a_new_passage() -> None:
    events = [
        created(7, DOING, h(0)),
        moved(7, DOING, REVIEW, h(1)),
        moved(7, REVIEW, DOING, h(3)),
        moved(7, DOING, REVIEW, h(6)),
    ]

    closed = [(p.column_id, p.entered, p.left) for p in passages(events) if p.left]

    assert closed == [(DOING, h(0), h(1)), (REVIEW, h(1), h(3)), (DOING, h(3), h(6))]


@pytest.mark.unit
def test_a_skipped_column_has_no_passage() -> None:
    events = [created(7, BACKLOG, h(0)), moved(7, BACKLOG, REVIEW, h(2))]

    assert {p.column_id for p in passages(events)} == {BACKLOG, REVIEW}


@pytest.mark.unit
def test_archiving_closes_and_unarchiving_opens_in_the_column_it_comes_back_to() -> None:
    events = [
        created(7, DOING, h(0)),
        archived(7, DOING, h(2)),
        unarchived(7, DOING, h(50)),
    ]

    assert passages(events) == [
        Passage(7, "K7", DOING, h(0), h(2)),
        Passage(7, "K7", DOING, h(50), None),
    ]


@pytest.mark.unit
def test_an_archived_card_has_no_open_passage() -> None:
    assert passages([created(7, DOING, h(0)), archived(7, DOING, h(2))]) == [
        Passage(7, "K7", DOING, h(0), h(2))
    ]


@pytest.mark.unit
def test_a_removed_columns_move_follows_the_move_rule() -> None:
    """remove_column records a plain `moved` from the removed column."""
    removed = 99
    events = [created(7, removed, h(0)), moved(7, removed, DOING, h(5))]

    assert passages(events)[0] == Passage(7, "K7", removed, h(0), h(5))


@pytest.mark.unit
@pytest.mark.parametrize(
    "events",
    [
        # No `created`: the card's first known column event is a move.
        [moved(7, BACKLOG, DOING, h(1))],
        # A move from a column the card was not in.
        [created(7, BACKLOG, h(0)), moved(7, REVIEW, DOING, h(1))],
        # An archive of a column the card was not in.
        [created(7, BACKLOG, h(0)), archived(7, REVIEW, h(1)), unarchived(7, DOING, h(1))],
        # A second opening with one still open.
        [created(7, BACKLOG, h(0)), unarchived(7, DOING, h(1))],
    ],
)
def test_a_passage_with_no_known_entry_is_dropped(events: list[ColumnEvent]) -> None:
    assert passages(events) == [Passage(7, "K7", DOING, h(1), None)]


@pytest.mark.unit
@pytest.mark.parametrize(("percent", "expected"), [(50, 3), (90, 5), (100, 5), (10, 1), (1, 1)])
def test_nearest_rank(percent: int, expected: int) -> None:
    assert nearest_rank([1, 2, 3, 4, 5], percent) == expected


@pytest.mark.unit
def test_the_median_of_an_even_count_is_the_lower_middle() -> None:
    assert nearest_rank([10, 20, 30, 40], 50) == 20


@pytest.mark.unit
def test_stats_count_the_passages_that_left_in_the_period() -> None:
    """Median, p90 (nearest rank) and mean of the closed passages whose exit
    is in the period; the entry may be before it."""
    events = []
    for task, hours in enumerate([1, 2, 3, 4, 10], start=1):
        events += [created(task, DOING, h(-0.5)), moved(task, DOING, REVIEW, h(hours - 0.5))]
    # Left before the period: not counted.
    events += [created(9, DOING, h(-30)), moved(9, DOING, REVIEW, h(-1))]

    doing = stage(times(events), DOING)

    assert doing.stats == StageStats(
        passages=5, median_seconds=3 * HOUR, p90_seconds=10 * HOUR, mean_seconds=4 * HOUR
    )


@pytest.mark.unit
def test_a_passage_under_a_minute_is_ignored() -> None:
    """A drag corrected at once does not pull the median to zero."""
    events = [
        created(7, BACKLOG, h(0)),
        moved(7, BACKLOG, DOING, h(1)),
        moved(7, DOING, REVIEW, h(1) + timedelta(seconds=59)),
        created(8, BACKLOG, h(0)),
        moved(8, BACKLOG, DOING, h(1)),
        moved(8, DOING, REVIEW, h(1) + timedelta(seconds=60)),
    ]

    assert stage(times(events), DOING).stats == StageStats(1, 60, 60, 60)


@pytest.mark.unit
def test_an_empty_period_has_no_numbers_and_no_bottleneck() -> None:
    result = times([])

    assert result.bottleneck_column_id is None
    assert [one.stats for one in result.stages] == [
        StageStats(0, None, None, None),
        StageStats(0, None, None, None),
        StageStats(0, None, None, None),
        None,
    ]
    assert stage(result, DOING).now == StageNow(0, None, None, over_p90=False)


@pytest.mark.unit
def test_the_last_column_has_no_stats_only_now() -> None:
    events = [
        created(7, REVIEW, h(-2)),
        moved(7, REVIEW, DONE, h(0)),
        moved(7, DONE, REVIEW, h(10)),
        moved(7, REVIEW, DONE, h(20)),
    ]

    done = stage(times(events), DONE)

    assert done.stats is None
    assert done.now.count == 1


@pytest.mark.unit
def test_stages_follow_the_board_order() -> None:
    assert [(one.column_id, one.column_name) for one in times([]).stages] == list(COLUMNS)


@pytest.mark.unit
def test_now_counts_the_open_passages_with_their_median_age_and_the_oldest() -> None:
    events = [
        created(7, DOING, NOW - timedelta(hours=30)),
        created(8, DOING, NOW - timedelta(hours=2)),
        created(9, DOING, NOW - timedelta(hours=5)),
        created(10, DOING, NOW - timedelta(hours=1)),
        archived(10, DOING, NOW - timedelta(minutes=10)),
    ]

    assert stage(times(events), DOING).now == StageNow(
        count=3,
        median_age_seconds=5 * HOUR,
        oldest=OldestCard(task_id=7, key="K7", age_seconds=30 * HOUR),
        over_p90=False,
    )


def _five_in(column: int, hours: float, first_task: int) -> list[ColumnEvent]:
    """Five passages of `hours` each through `column`, all left in the period."""
    events = []
    for task in range(first_task, first_task + 5):
        events += [
            created(task, column, h(1)),
            moved(task, column, DONE, h(1 + hours)),
        ]
    return events


@pytest.mark.unit
def test_the_oldest_card_over_p90_is_flagged_when_the_column_is_ranked() -> None:
    events = [*_five_in(DOING, 2, 100), created(7, DOING, NOW - timedelta(hours=3))]

    now = stage(times(events), DOING).now

    assert now.over_p90 is True
    assert now.oldest == OldestCard(7, "K7", 3 * HOUR)


@pytest.mark.unit
def test_over_p90_needs_five_passages() -> None:
    events = [*_five_in(DOING, 2, 100)[:8], created(7, DOING, NOW - timedelta(hours=3))]

    assert stage(times(events), DOING).now.over_p90 is False


@pytest.mark.unit
def test_the_oldest_card_within_p90_is_not_flagged() -> None:
    events = [*_five_in(DOING, 2, 100), created(7, DOING, NOW - timedelta(hours=1))]

    assert stage(times(events), DOING).now.over_p90 is False


@pytest.mark.unit
def test_the_bottleneck_is_the_highest_median_among_the_middle_columns() -> None:
    events = _five_in(DOING, 2, 100) + _five_in(REVIEW, 8, 200)

    assert times(events).bottleneck_column_id == REVIEW


@pytest.mark.unit
def test_the_first_and_the_last_column_are_not_ranked() -> None:
    """The first column is the entry queue: it would always be the slowest."""
    events = _five_in(BACKLOG, 90, 100) + _five_in(DOING, 2, 200)

    assert times(events).bottleneck_column_id == DOING


@pytest.mark.unit
def test_a_column_under_five_passages_is_not_ranked() -> None:
    events = _five_in(DOING, 2, 100) + _five_in(REVIEW, 8, 200)[:8]

    result = times(events)

    assert result.bottleneck_column_id == DOING
    assert stage(result, REVIEW).stats == StageStats(4, 8 * HOUR, 8 * HOUR, 8 * HOUR)


@pytest.mark.unit
def test_a_tie_goes_to_the_earlier_column() -> None:
    events = _five_in(DOING, 4, 100) + _five_in(REVIEW, 4, 200)

    assert times(events).bottleneck_column_id == DOING


@pytest.mark.unit
def test_a_passage_in_a_column_no_longer_on_the_board_is_not_shown() -> None:
    events = [created(7, 99, h(0)), moved(7, 99, DOING, h(5))]

    assert [one.column_id for one in times(events).stages] == [BACKLOG, DOING, REVIEW, DONE]
    assert all(one.stats is None or one.stats.passages == 0 for one in times(events).stages)

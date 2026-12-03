from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from apps.tasks.domain.column_times import ColumnEvent, Stage, StageNow, StageStats
from apps.tasks.domain.exceptions import InvalidReportPeriod
from apps.tasks.domain.work_reports import (
    NO_PERSON,
    BoardReport,
    Contributor,
    ContributorBoard,
    ContributorKind,
    ContributorReport,
    DayCount,
    Entry,
    Period,
    ReportBoard,
    ReportScope,
    Rows,
    Totals,
    WorkReport,
    build_report,
    credential_ids,
    delivered_task_ids,
    edge_column_ids,
    period,
    scope_for,
)

# 27/11/2026 12:00 in São Paulo (UTC-3, no daylight saving time since 2019).
NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
SPAN = period(7, NOW)
TODO, DOING, DONE = 10, 11, 12
PLANS = ReportBoard(
    id=1,
    name="Plans",
    private=False,
    first_column_id=TODO,
    done_column_id=DONE,
    done_column_name="Done",
)
OPS = ReportBoard(
    id=2,
    name="Ops",
    private=True,
    first_column_id=20,
    done_column_id=22,
    done_column_name="Shipped",
)
ANA, BIA = 100, 101


def at(day: int, hour: int = 15) -> datetime:
    """A moment in November 2026, in UTC (São Paulo is 3 hours behind)."""
    return datetime(2026, 11, day, hour, 0, tzinfo=UTC)


def entry(
    task_id: int,
    kind: str,
    when: datetime,
    *,
    board_id: int = 1,
    column_id: int | None = None,
    person: int | None = None,
    actor_kind: str = "person",
    credential: tuple[str, int] | None = None,
) -> Entry:
    return Entry(
        task_id=task_id,
        board_id=board_id,
        kind=kind,
        at=when,
        actor_kind=actor_kind,
        person_id=person,
        credential_kind=None if credential is None else credential[0],
        credential_id=None if credential is None else credential[1],
        column_id=column_id,
    )


def report(
    entries: list[Entry],
    *,
    credential_people: dict[int, int] | None = None,
    people: dict[int, str] | None = None,
    in_progress: list[tuple[int, int]] | None = None,
    waiting: dict[int, int] | None = None,
) -> WorkReport:
    return build_report(
        SPAN,
        [PLANS],
        entries,
        credential_people=credential_people or {},
        people={ANA: "Ana", BIA: "Bia"} if people is None else people,
        in_progress=in_progress or [],
        waiting=waiting or {},
        column_events=[],
    )


def board_row(
    entries: list[Entry],
    *,
    in_progress: list[tuple[int, int]] | None = None,
    waiting: dict[int, int] | None = None,
) -> BoardReport:
    return report(entries, in_progress=in_progress, waiting=waiting).boards[0]


def days(*counts: int) -> tuple[DayCount, ...]:
    """Counts for 21..27 November, the 7 days of SPAN."""
    return tuple(DayCount(date(2026, 11, 21 + i), count) for i, count in enumerate(counts))


@pytest.mark.unit
class TestPeriod:
    def test_the_last_n_sao_paulo_days_today_included(self) -> None:
        span = period(7, NOW)

        assert span == Period(start=datetime(2026, 11, 21, 3, 0, tzinfo=UTC), end=NOW, days=7)
        assert span.dates[0] == date(2026, 11, 21)
        assert span.dates[-1] == date(2026, 11, 27)
        assert len(span.dates) == 7

    def test_today_is_the_sao_paulo_day_not_the_utc_one(self) -> None:
        # 01:00 UTC on the 28th is still the 27th in São Paulo.
        span = period(7, datetime(2026, 11, 28, 1, 0, tzinfo=UTC))

        assert span.dates[-1] == date(2026, 11, 27)

    @pytest.mark.parametrize("days", [7, 30, 90])
    def test_takes_7_30_or_90_days(self, days: int) -> None:
        assert len(period(days, NOW).dates) == days

    @pytest.mark.parametrize("days", [0, 1, 14, 91, -7])
    def test_refuses_any_other_number_of_days(self, days: int) -> None:
        with pytest.raises(
            InvalidReportPeriod, match=rf"^A report covers 7, 30 or 90 days, not {days}\.$"
        ):
            period(days, NOW)


@pytest.mark.unit
class TestEdgeColumns:
    def test_the_first_and_the_done_column_of_each_board(self) -> None:
        assert edge_column_ids([PLANS, OPS]) == {TODO, DONE, 20, 22}


@pytest.mark.unit
class TestCredentialIds:
    def test_the_workspace_credentials_agents_acted_through(self) -> None:
        entries = [
            entry(1, "moved", at(25), actor_kind="agent", credential=("oauth", 7)),
            entry(1, "comment", at(25), actor_kind="agent", credential=("workspace_token", 8)),
            # An agent token is the agent itself: no person behind it.
            entry(1, "comment", at(25), actor_kind="agent", credential=("agent_token", 9)),
            entry(1, "comment", at(25), actor_kind="agent"),
        ]

        assert credential_ids(entries) == {7, 8}


@pytest.mark.unit
class TestDeliveredTaskIds:
    def test_the_cards_that_entered_the_done_column_in_the_period(self) -> None:
        entries = [
            entry(1, "moved", at(25), column_id=DONE, person=ANA),
            entry(2, "created", at(25), column_id=DONE, person=ANA),
            entry(3, "moved", at(25), column_id=DOING, person=ANA),
            # Before the period: not delivered in it.
            entry(4, "moved", at(20), column_id=DONE, person=ANA),
            # An entry that names a column but is not a move or a creation.
            entry(5, "archived", at(25), column_id=DONE, person=ANA),
        ]

        assert delivered_task_ids(SPAN, entries, [PLANS]) == {1, 2}


@pytest.mark.unit
class TestBoardNumbers:
    def test_delivered_counts_a_card_once_on_its_last_delivery_day(self) -> None:
        row = board_row(
            [
                entry(1, "moved", at(22), column_id=DONE, person=ANA),
                entry(1, "moved", at(23), column_id=DOING, person=ANA),
                entry(1, "moved", at(25), column_id=DONE, person=ANA),
            ]
        )

        assert row.delivered == 1
        assert row.delivered_by_day == days(0, 0, 0, 0, 1, 0, 0)

    def test_a_card_created_in_the_done_column_is_delivered(self) -> None:
        row = board_row([entry(1, "created", at(24), column_id=DONE, person=ANA)])

        assert (row.delivered, row.created) == (1, 1)

    def test_a_move_to_another_board_s_done_column_is_not_a_delivery(self) -> None:
        row = board_row([entry(1, "moved", at(24), column_id=22, person=ANA)])

        assert row.delivered == 0

    def test_entries_before_the_period_count_nothing(self) -> None:
        row = board_row(
            [
                entry(1, "created", at(20), column_id=TODO, person=ANA),
                entry(1, "moved", at(20), column_id=DONE, person=ANA),
            ]
        )

        assert (row.delivered, row.created, row.worked) == (0, 0, 0)

    def test_the_day_is_the_sao_paulo_day(self) -> None:
        # 02:00 UTC on the 25th is 23:00 on the 24th in São Paulo.
        row = board_row([entry(1, "moved", at(25, hour=2), column_id=DONE, person=ANA)])

        assert row.delivered_by_day == days(0, 0, 0, 1, 0, 0, 0)

    def test_created_counts_the_cards_created_in_the_period(self) -> None:
        row = board_row(
            [
                entry(1, "created", at(22), column_id=TODO, person=ANA),
                entry(2, "created", at(26), column_id=TODO, person=ANA),
            ]
        )

        assert row.created == 2

    def test_worked_counts_distinct_cards_moved_delivered_ones_included(self) -> None:
        row = board_row(
            [
                entry(1, "moved", at(22), column_id=DOING, person=ANA),
                entry(1, "moved", at(22, hour=18), column_id=TODO, person=ANA),
                entry(1, "moved", at(24), column_id=DOING, person=ANA),
                entry(2, "moved", at(24), column_id=DONE, person=ANA),
                # A comment or a status change is not work on the board.
                entry(3, "comment", at(24), person=ANA),
                entry(4, "status_changed", at(24), actor_kind="agent"),
            ]
        )

        assert row.worked == 2
        # Card 1 counts on both its days: the days add up to more than 2.
        assert row.worked_by_day == days(0, 1, 0, 2, 0, 0, 0)

    def test_in_progress_now_and_how_many_had_no_move(self) -> None:
        row = board_row(
            [entry(1, "moved", at(24), column_id=DOING, person=ANA)],
            in_progress=[(1, 1), (2, 1), (3, 1), (9, 2)],
        )

        assert (row.in_progress_now, row.in_progress_quiet) == (3, 2)

    def test_waiting_on_a_person(self) -> None:
        assert board_row([], waiting={1: 4, 2: 1}).waiting_now == 4

    def test_a_board_without_anything_still_shows(self) -> None:
        assert board_row([]) == BoardReport(
            id=1,
            name="Plans",
            private=False,
            done_column_id=DONE,
            done_column_name="Done",
            delivered=0,
            created=0,
            worked=0,
            in_progress_now=0,
            in_progress_quiet=0,
            waiting_now=0,
            delivered_by_day=days(0, 0, 0, 0, 0, 0, 0),
            worked_by_day=days(0, 0, 0, 0, 0, 0, 0),
        )


@pytest.mark.unit
def test_each_board_gets_the_time_in_its_own_columns() -> None:
    """K407: a board's stages read only its own cards' column events."""
    plans = replace(PLANS, columns=((TODO, "To do"), (DOING, "Doing"), (DONE, "Done")))
    ops = replace(OPS, columns=((20, "In"), (21, "Fixing"), (22, "Shipped")))
    events = [
        ColumnEvent(1, 1, "P1", "created", at(22), TODO),
        ColumnEvent(1, 1, "P1", "moved", at(22, 17), DOING, TODO),
        ColumnEvent(2, 2, "O2", "created", at(23), 21),
    ]

    result = build_report(
        SPAN,
        [plans, ops],
        [],
        credential_people={},
        people={},
        in_progress=[],
        waiting={},
        column_events=events,
    )

    nobody = StageNow(0, None, None, over_p90=False)
    assert result.boards[0].stages[0] == Stage(
        TODO, "To do", StageStats(1, 7200, 7200, 7200), nobody
    )
    assert result.boards[0].stages[1].now.count == 1
    assert [stage.now.count for stage in result.boards[1].stages] == [0, 1, 0]
    assert result.boards[1].stages[0].stats == StageStats(0, None, None, None)
    assert result.boards[0].bottleneck_column_id is None


@pytest.mark.unit
def test_no_column_events_leaves_the_stages_out() -> None:
    """K407.2: a page view that does not show the time in each column."""
    plans = replace(PLANS, columns=((TODO, "To do"), (DOING, "Doing"), (DONE, "Done")))

    result = build_report(
        SPAN,
        [plans],
        [],
        credential_people={},
        people={},
        in_progress=[],
        waiting={},
        column_events=None,
    )

    assert (result.boards[0].stages, result.boards[0].bottleneck_column_id) == ((), None)


@pytest.mark.unit
class TestTotals:
    def test_the_sum_of_the_boards(self) -> None:
        result = build_report(
            SPAN,
            [PLANS, OPS],
            [
                entry(1, "created", at(22), column_id=TODO, person=ANA),
                entry(1, "moved", at(23), column_id=DONE, person=ANA),
                entry(2, "moved", at(23), board_id=2, column_id=22, person=ANA),
                entry(3, "moved", at(23), board_id=2, column_id=21, person=ANA),
            ],
            credential_people={},
            people={ANA: "Ana"},
            in_progress=[(3, 2), (4, 1)],
            waiting={1: 1, 2: 2},
            column_events=[],
        )

        assert result.totals == Totals(
            delivered=2, created=1, worked=3, in_progress_now=2, in_progress_quiet=1, waiting_now=3
        )
        assert [board.id for board in result.boards] == [1, 2]
        assert result.period == SPAN


@pytest.mark.unit
class TestContributors:
    def test_a_card_counts_once_for_each_person_who_acted_on_it(self) -> None:
        result = report(
            [
                entry(1, "moved", at(24), column_id=DOING, person=ANA),
                entry(1, "comment", at(24), person=ANA),
                entry(1, "moved", at(25), column_id=DONE, person=BIA),
            ]
        )

        assert result.contributors == (
            ContributorReport(
                kind=ContributorKind.PERSON,
                id=ANA,
                name="Ana",
                delivered=1,
                worked=1,
                delivered_by_day=days(0, 0, 0, 0, 1, 0, 0),
                worked_by_day=days(0, 0, 0, 1, 1, 0, 0),
                boards=(ContributorBoard(id=1, name="Plans", delivered=1, worked=1),),
            ),
            ContributorReport(
                kind=ContributorKind.PERSON,
                id=BIA,
                name="Bia",
                delivered=1,
                worked=1,
                delivered_by_day=days(0, 0, 0, 0, 1, 0, 0),
                worked_by_day=days(0, 0, 0, 1, 1, 0, 0),
                boards=(ContributorBoard(id=1, name="Plans", delivered=1, worked=1),),
            ),
        )

    def test_delivered_counts_who_acted_before_the_period_until_the_delivery(self) -> None:
        result = report(
            [
                # Ana wrote the card weeks ago; Bia commented after it was done.
                entry(1, "created", at(1), column_id=TODO, person=ANA),
                entry(1, "moved", at(25), column_id=DONE, actor_kind="system"),
                entry(1, "comment", at(26), person=BIA),
            ]
        )

        delivered = {c.name: c.delivered for c in result.contributors}
        assert delivered == {"Ana": 1, "Bia": 0}

    def test_worked_counts_who_acted_on_a_moved_card_in_the_period(self) -> None:
        result = report(
            [
                entry(1, "created", at(1), column_id=TODO, person=ANA),
                entry(1, "moved", at(25), column_id=DOING, person=BIA),
                # Acting on a card nobody moved is not work on the board.
                entry(2, "comment", at(25), person=ANA),
            ]
        )

        worked = {c.name: c.worked for c in result.contributors}
        assert worked == {"Bia": 1}

    def test_an_agent_counts_for_the_person_whose_connection_it_acted_through(self) -> None:
        result = report(
            [
                entry(
                    1, "moved", at(25), column_id=DONE, actor_kind="agent", credential=("oauth", 7)
                )
            ],
            credential_people={7: BIA},
        )

        assert [(c.kind, c.id, c.delivered) for c in result.contributors] == [
            (ContributorKind.PERSON, BIA, 1)
        ]

    @pytest.mark.parametrize(
        ("actor_kind", "credential"),
        [
            ("agent", ("agent_token", 7)),
            ("agent", ("oauth", 8)),  # a credential whose person is gone
            ("agent", None),  # before K31 entries named no credential
            ("integration", None),
            ("person", None),  # a deleted person
        ],
    )
    def test_no_person_behind_the_action(
        self, actor_kind: str, credential: tuple[str, int] | None
    ) -> None:
        result = report(
            [
                entry(
                    1,
                    "moved",
                    at(25),
                    column_id=DONE,
                    actor_kind=actor_kind,
                    credential=credential,
                )
            ],
            credential_people={7: ANA},
        )

        assert [(c.kind, c.id, c.name, c.delivered) for c in result.contributors] == [
            (ContributorKind.NONE, None, NO_PERSON, 1)
        ]

    def test_the_system_is_nobody(self) -> None:
        result = report([entry(1, "moved", at(25), column_id=DONE, actor_kind="system")])

        assert result.contributors == ()

    def test_most_delivered_first_then_most_worked_then_name_and_no_person_last(self) -> None:
        result = report(
            [
                entry(1, "moved", at(25), column_id=DONE, actor_kind="integration"),
                entry(1, "comment", at(25), person=BIA),
                entry(2, "moved", at(25), column_id=DONE, actor_kind="integration"),
                entry(3, "moved", at(25), column_id=DOING, person=ANA),
                entry(4, "moved", at(25), column_id=DOING, person=ANA),
                entry(5, "moved", at(25), column_id=DOING, person=200),
                entry(6, "moved", at(25), column_id=DOING, person=201),
            ],
            people={ANA: "Ana", BIA: "Bia", 200: "Zoe", 201: "Caio"},
        )

        assert [c.name for c in result.contributors] == ["Bia", "Ana", "Caio", "Zoe", NO_PERSON]

    def test_one_line_per_board_in_the_boards_order(self) -> None:
        result = build_report(
            SPAN,
            [PLANS, OPS],
            [
                entry(1, "moved", at(25), board_id=2, column_id=22, person=ANA),
                entry(2, "moved", at(25), column_id=DOING, person=ANA),
                entry(3, "moved", at(25), column_id=DOING, person=BIA),
            ],
            credential_people={},
            people={ANA: "Ana", BIA: "Bia"},
            in_progress=[],
            waiting={},
            column_events=[],
        )

        lines = {c.name: c.boards for c in result.contributors}
        assert lines == {
            "Ana": (
                ContributorBoard(id=1, name="Plans", delivered=0, worked=1),
                ContributorBoard(id=2, name="Ops", delivered=1, worked=1),
            ),
            # No line for a board the person did nothing on.
            "Bia": (ContributorBoard(id=1, name="Plans", delivered=0, worked=1),),
        }

    def test_a_contributor_has_a_value_type(self) -> None:
        assert Contributor.person(ANA) == Contributor(ContributorKind.PERSON, ANA)
        assert Contributor.nobody() == Contributor(ContributorKind.NONE, None)


@pytest.mark.unit
class TestScopeFor:
    @pytest.mark.parametrize(
        ("is_owner", "leads_a_team", "expected"),
        [
            (True, False, ReportScope.WORKSPACE),
            (True, True, ReportScope.WORKSPACE),
            (False, True, ReportScope.TEAMS),
            (False, False, ReportScope.MEMBER),
        ],
    )
    def test_an_owner_a_team_leader_or_any_other_member(
        self, is_owner: bool, leads_a_team: bool, expected: ReportScope
    ) -> None:
        assert scope_for(is_owner=is_owner, leads_a_team=leads_a_team) is expected


@pytest.mark.unit
class TestRows:
    """K410/K415: whose actions "By person" counts on which boards."""

    ENTRIES = (
        entry(1, "moved", at(24), column_id=DOING, person=ANA),
        entry(2, "moved", at(24), column_id=DOING, person=BIA),
        entry(3, "moved", at(24), column_id=DOING),
        entry(4, "moved", at(25), board_id=2, column_id=22, person=ANA),
        entry(5, "moved", at(25), board_id=2, column_id=21, person=BIA),
    )

    def lines(self, rows: Rows) -> dict[str, tuple[int, int, tuple[str, ...]]]:
        result = build_report(
            SPAN,
            [PLANS, OPS],
            list(self.ENTRIES),
            credential_people={},
            people={ANA: "Ana", BIA: "Bia"},
            in_progress=[],
            waiting={},
            column_events=[],
            by_person=rows,
        )
        # The boards' numbers never change with the rows.
        assert [(b.delivered, b.worked) for b in result.boards] == [(0, 3), (1, 2)]
        return {
            c.name: (c.delivered, c.worked, tuple(b.name for b in c.boards))
            for c in result.contributors
        }

    def test_everyone_everywhere_by_default(self) -> None:
        assert self.lines(Rows()) == {
            "Ana": (1, 2, ("Plans", "Ops")),
            "Bia": (0, 2, ("Plans", "Ops")),
            NO_PERSON: (0, 1, ("Plans",)),
        }

    def test_a_member_gets_only_their_own_row(self) -> None:
        assert self.lines(Rows(reader=BIA, everyone_on=frozenset())) == {
            "Bia": (0, 2, ("Plans", "Ops")),
        }

    def test_a_leader_gets_everyone_on_the_boards_they_lead_and_themselves_elsewhere(
        self,
    ) -> None:
        """Ana leads Plans and opens Ops: Bia's row counts Plans only."""
        assert self.lines(Rows(reader=ANA, everyone_on=frozenset({PLANS.id}))) == {
            "Ana": (1, 2, ("Plans", "Ops")),
            "Bia": (0, 1, ("Plans",)),
            NO_PERSON: (0, 1, ("Plans",)),
        }

    def test_who_did_nothing_has_no_row(self) -> None:
        assert self.lines(Rows(reader=999, everyone_on=frozenset())) == {}

"""The work report (K400): what the boards delivered and worked on in the
last 7, 30 or 90 days, per board and per person. Spec: K400 comments
21942 (the screen, the access, the MCP contract) and 21935 (the data).

Every number comes from what is already stored:

- Delivered: cards that entered their board's last column in the period
  (a `moved` to it, or a `created` in it), each card once, on the day of
  its last entry there. A card archived afterwards still counts: its
  timeline stays.
- Created: `created` entries in the period.
- Worked: distinct cards with at least one `moved` in the period,
  delivered ones included. A comment or a status change without a move is
  not work on the board. Per day, a card counts on every day it moved, so
  the days may add up to more than the total.
- In progress now: cards not archived outside the first and the last
  column; "quiet" the ones among them with no `moved` in the period.
- Waiting on a person: open approval requests, now.
- Time in each column (K407): domain/column_times.py, per board.

Per person, a card counts once for a person who acted on it, or whose
connection (K240: a workspace token or OAuth connection they issued or
approved) an agent acted through: until its delivery for Delivered, in
the period for Worked. An agent has no number of its own. What came from
an agent token, an integration, a credential whose person is gone, a
deleted person or an agent before K31 named credentials falls in "No
person". The system is nobody.

Who reads it: ReportScope. The period is N São Paulo calendar days, today included: from 00:00 of
the first day until now, so the bars have exactly N days.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.column_times import ColumnEvent, ColumnTimes, Stage, column_times
from apps.tasks.domain.exceptions import InvalidReportPeriod

REPORT_DAYS = (7, 30, 90)
DEFAULT_REPORT_DAYS = 7
REPORT_TIMEZONE = ZoneInfo("America/Sao_Paulo")
NO_PERSON = "No person"
# The credentials with a person behind them (agents.domain.credentials
# CredentialKind): an agent token is the agent itself.
_PERSON_CREDENTIALS = frozenset({"workspace_token", "oauth"})
_DELIVERING = frozenset({ActivityKind.MOVED.value, ActivityKind.CREATED.value})


@dataclass(frozen=True)
class Period:
    start: datetime
    end: datetime
    days: int

    @property
    def dates(self) -> tuple[date, ...]:
        first = _day(self.start)
        return tuple(first + timedelta(days=offset) for offset in range(self.days))


def period(days: int, now: datetime) -> Period:
    """The last `days` São Paulo days until `now`, today included."""
    if days not in REPORT_DAYS:
        raise InvalidReportPeriod(days)
    first = _day(now) - timedelta(days=days - 1)
    return Period(start=datetime.combine(first, time(), REPORT_TIMEZONE), end=now, days=days)


def _day(moment: datetime) -> date:
    return moment.astimezone(REPORT_TIMEZONE).date()


@dataclass(frozen=True)
class ReportBoard:
    """A board in the report's scope, with the columns the numbers read."""

    id: int
    name: str
    private: bool
    first_column_id: int
    done_column_id: int
    done_column_name: str
    # Every column, (id, name) left to right (K407).
    columns: tuple[tuple[int, str], ...] = ()


def edge_column_ids(boards: Iterable[ReportBoard]) -> set[int]:
    """The columns a card in progress is not in: each board's first and last."""
    return {column for board in boards for column in (board.first_column_id, board.done_column_id)}


@dataclass(frozen=True)
class Entry:
    """A timeline entry as the report reads it. `column_id`: the column a
    move went to, or a card was created in (None for the other kinds).
    `credential_*`: the credential an agent acted through (K31), if any."""

    task_id: int
    board_id: int
    kind: str
    at: datetime
    actor_kind: str
    person_id: int | None
    credential_kind: str | None
    credential_id: int | None
    column_id: int | None


def credential_ids(entries: Iterable[Entry]) -> set[int]:
    """The workspace credentials agents acted through: whose they are says
    whose agents those were."""
    return {
        entry.credential_id
        for entry in entries
        if entry.credential_kind in _PERSON_CREDENTIALS and entry.credential_id is not None
    }


def _delivered_at(entries: Iterable[Entry], boards: Iterable[ReportBoard]) -> dict[int, datetime]:
    done = {board.id: board.done_column_id for board in boards}
    delivered: dict[int, datetime] = {}
    for entry in entries:
        if entry.kind in _DELIVERING and entry.column_id == done.get(entry.board_id):
            delivered[entry.task_id] = max(entry.at, delivered.get(entry.task_id, entry.at))
    return delivered


def delivered_task_ids(
    span: Period, entries: Iterable[Entry], boards: Iterable[ReportBoard]
) -> set[int]:
    """The cards delivered in the period: their entries before it name who
    else worked on them."""
    return set(_delivered_at(_within(span, entries), boards))


def _within(span: Period, entries: Iterable[Entry]) -> list[Entry]:
    return [entry for entry in entries if entry.at >= span.start]


class ContributorKind(StrEnum):
    PERSON = "person"
    NONE = "none"


@dataclass(frozen=True)
class Contributor:
    kind: ContributorKind
    id: int | None

    @classmethod
    def person(cls, person_id: int) -> "Contributor":
        return cls(ContributorKind.PERSON, person_id)

    @classmethod
    def nobody(cls) -> "Contributor":
        return cls(ContributorKind.NONE, None)


def _contributor(entry: Entry, credential_people: Mapping[int, int]) -> Contributor | None:
    if entry.actor_kind == "system":
        return None
    if entry.actor_kind == "person" and entry.person_id is not None:
        return Contributor.person(entry.person_id)
    if entry.actor_kind == "agent" and entry.credential_kind in _PERSON_CREDENTIALS:
        person_id = credential_people.get(entry.credential_id or 0)
        if person_id is not None:
            return Contributor.person(person_id)
    return Contributor.nobody()


@dataclass(frozen=True)
class DayCount:
    date: date
    count: int


@dataclass(frozen=True)
class BoardReport:
    id: int
    name: str
    private: bool
    done_column_id: int
    done_column_name: str
    delivered: int
    created: int
    worked: int
    in_progress_now: int
    in_progress_quiet: int
    waiting_now: int
    delivered_by_day: tuple[DayCount, ...]
    worked_by_day: tuple[DayCount, ...]
    # Time in each column, in board order, and the slowest one (K407).
    stages: tuple[Stage, ...] = ()
    bottleneck_column_id: int | None = None


@dataclass(frozen=True)
class ContributorBoard:
    id: int
    name: str
    delivered: int
    worked: int


@dataclass(frozen=True)
class ContributorReport:
    kind: ContributorKind
    id: int | None
    name: str
    delivered: int
    worked: int
    delivered_by_day: tuple[DayCount, ...]
    worked_by_day: tuple[DayCount, ...]
    boards: tuple[ContributorBoard, ...]


@dataclass(frozen=True)
class Totals:
    delivered: int
    created: int
    worked: int
    in_progress_now: int
    in_progress_quiet: int
    waiting_now: int


class ReportScope(StrEnum):
    """Who reads the work report, on which boards (K400, comment 21942;
    K400.3; K410, request 503; K415, request 505): a workspace Owner on
    every board, anyone else on the boards they open. Whose rows: Rows."""

    WORKSPACE = "workspace"
    TEAMS = "teams"
    MEMBER = "member"


def scope_for(*, is_owner: bool, leads_a_team: bool) -> ReportScope:
    if is_owner:
        return ReportScope.WORKSPACE
    return ReportScope.TEAMS if leads_a_team else ReportScope.MEMBER


@dataclass(frozen=True)
class WorkReport:
    period: Period
    totals: Totals
    boards: tuple[BoardReport, ...]
    contributors: tuple[ContributorReport, ...]
    scope: ReportScope = ReportScope.WORKSPACE


@dataclass(frozen=True)
class Rows:
    """Whose actions "By person" counts on which boards (K410, K415):
    everyone's on `everyone_on` (None: every board), only the `reader`'s
    on the others. So a colleague's row holds only the numbers of the
    boards the reader sees everyone on, and the boards' own numbers never
    change. An Owner: everyone everywhere; a team leader: everyone on the
    boards of the teams they lead; any other member: nobody but
    themselves."""

    reader: int | None = None
    everyone_on: frozenset[int] | None = None

    def count(self, who: Contributor, board_id: int) -> bool:
        if self.everyone_on is None or board_id in self.everyone_on:
            return True
        return self.reader is not None and who == Contributor.person(self.reader)


EVERYONE = Rows()


@dataclass(frozen=True)
class _Work:
    """What the entries say, by card: when each was delivered, the days
    each moved, and who acted on each."""

    delivered_at: dict[int, datetime]
    moved_on: dict[int, set[date]]
    board_of: dict[int, int]
    delivered_by: dict[Contributor, set[int]]
    worked_by: dict[Contributor, set[int]]


def _work(
    span: Period,
    boards: Sequence[ReportBoard],
    entries: Sequence[Entry],
    credential_people: Mapping[int, int],
    rows: Rows,
) -> _Work:
    in_period = _within(span, entries)
    delivered_at = _delivered_at(in_period, boards)
    moved_on: dict[int, set[date]] = defaultdict(set)
    for entry in in_period:
        if entry.kind == ActivityKind.MOVED.value:
            moved_on[entry.task_id].add(_day(entry.at))
    delivered_by: dict[Contributor, set[int]] = defaultdict(set)
    worked_by: dict[Contributor, set[int]] = defaultdict(set)
    for entry in entries:
        who = _contributor(entry, credential_people)
        if who is None or not rows.count(who, entry.board_id):
            continue
        delivery = delivered_at.get(entry.task_id)
        if delivery is not None and entry.at <= delivery:
            delivered_by[who].add(entry.task_id)
        if entry.task_id in moved_on and entry.at >= span.start:
            worked_by[who].add(entry.task_id)
    return _Work(
        delivered_at=delivered_at,
        moved_on=dict(moved_on),
        board_of={entry.task_id: entry.board_id for entry in entries},
        delivered_by=dict(delivered_by),
        worked_by=dict(worked_by),
    )


def _by_day(span: Period, days: Iterable[date]) -> tuple[DayCount, ...]:
    counts = Counter(days)
    return tuple(DayCount(day, counts[day]) for day in span.dates)


def _delivered_days(work: _Work, tasks: Iterable[int]) -> list[date]:
    return [_day(work.delivered_at[task]) for task in tasks]


def _worked_days(work: _Work, tasks: Iterable[int]) -> list[date]:
    return [day for task in tasks for day in work.moved_on[task]]


def _board_report(
    span: Period,
    board: ReportBoard,
    work: _Work,
    created: int,
    in_progress: list[int],
    waiting: int,
    column_events: list[ColumnEvent] | None,
) -> BoardReport:
    times = (
        ColumnTimes(stages=(), bottleneck_column_id=None)
        if column_events is None
        else column_times(board.columns, column_events, start=span.start, now=span.end)
    )
    delivered = [task for task in work.delivered_at if work.board_of[task] == board.id]
    worked = [task for task in work.moved_on if work.board_of[task] == board.id]
    return BoardReport(
        id=board.id,
        name=board.name,
        private=board.private,
        done_column_id=board.done_column_id,
        done_column_name=board.done_column_name,
        delivered=len(delivered),
        created=created,
        worked=len(worked),
        in_progress_now=len(in_progress),
        in_progress_quiet=sum(1 for task in in_progress if task not in work.moved_on),
        waiting_now=waiting,
        delivered_by_day=_by_day(span, _delivered_days(work, delivered)),
        worked_by_day=_by_day(span, _worked_days(work, worked)),
        stages=times.stages,
        bottleneck_column_id=times.bottleneck_column_id,
    )


def _contributor_report(
    span: Period,
    who: Contributor,
    work: _Work,
    boards: Sequence[ReportBoard],
    people: Mapping[int, str],
) -> ContributorReport:
    delivered = work.delivered_by.get(who, set())
    worked = work.worked_by.get(who, set())
    lines = []
    for board in boards:
        on_board = {task for task in delivered | worked if work.board_of[task] == board.id}
        if on_board:
            lines.append(
                ContributorBoard(
                    id=board.id,
                    name=board.name,
                    delivered=len(on_board & delivered),
                    worked=len(on_board & worked),
                )
            )
    name = NO_PERSON if who.id is None else people.get(who.id, "")
    return ContributorReport(
        kind=who.kind,
        id=who.id,
        name=name,
        delivered=len(delivered),
        worked=len(worked),
        delivered_by_day=_by_day(span, _delivered_days(work, delivered)),
        worked_by_day=_by_day(span, _worked_days(work, worked)),
        boards=tuple(lines),
    )


def _rank(contributor: ContributorReport) -> tuple[bool, int, int, str]:
    """Most delivered first, then most worked, then by name; No person last."""
    nobody = contributor.kind is ContributorKind.NONE
    return (nobody, -contributor.delivered, -contributor.worked, contributor.name)


def build_report(
    span: Period,
    boards: Sequence[ReportBoard],
    entries: Sequence[Entry],
    *,
    credential_people: Mapping[int, int],
    people: Mapping[int, str],
    in_progress: Iterable[tuple[int, int]],
    waiting: Mapping[int, int],
    column_events: Iterable[ColumnEvent] | None,
    by_person: Rows = EVERYONE,
) -> WorkReport:
    """The report of `boards` over `span`. `entries`: the boards' timeline
    entries of the period, plus the earlier ones of the cards delivered in
    it (delivered_task_ids). `credential_people`: credential id → the person
    behind it. `people`: person id → name. `in_progress`: (card, board) of
    the cards in progress now. `waiting`: board → open approval requests.
    `column_events`: each card's last column event before the period, then
    the column events of the period, oldest first (column_times); None
    leaves the time in each column out (no stages). `by_person`: whose actions
    "By person" counts on which board."""
    work = _work(span, boards, entries, credential_people, by_person)
    created = Counter(
        entry.board_id
        for entry in entries
        if entry.kind == ActivityKind.CREATED.value and entry.at >= span.start
    )
    progress: dict[int, list[int]] = defaultdict(list)
    for task_id, board_id in in_progress:
        progress[board_id].append(task_id)
    moves: dict[int, list[ColumnEvent]] = defaultdict(list)
    for event in column_events or ():
        moves[event.board_id].append(event)
    rows = tuple(
        _board_report(
            span,
            board,
            work,
            created[board.id],
            progress[board.id],
            waiting.get(board.id, 0),
            None if column_events is None else moves[board.id],
        )
        for board in boards
    )
    who = set(work.delivered_by) | set(work.worked_by)
    contributors = sorted(
        (_contributor_report(span, one, work, boards, people) for one in who), key=_rank
    )
    return WorkReport(
        period=span,
        totals=Totals(
            delivered=sum(row.delivered for row in rows),
            created=sum(row.created for row in rows),
            worked=sum(row.worked for row in rows),
            in_progress_now=sum(row.in_progress_now for row in rows),
            in_progress_quiet=sum(row.in_progress_quiet for row in rows),
            waiting_now=sum(row.waiting_now for row in rows),
        ),
        boards=rows,
        contributors=tuple(contributors),
    )

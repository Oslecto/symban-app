from dataclasses import dataclass
from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.agents.gateways import workspace_token_gateway
from apps.boards.domain.access import BoardVisibility, Viewer
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.gateways import board_access_gateway, board_gateway, column_gateway
from apps.boards.usecases import create_board
from apps.tasks._activity_helpers import rewrite_time
from apps.tasks._stalled_helpers import quiet_for
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import InvalidReportPeriod, ReportsNotAllowed
from apps.tasks.domain.work_reports import NO_PERSON, ContributorKind, ReportScope
from apps.tasks.gateways import activity_gateway
from apps.tasks.usecases import create_task, get_work_report, move_task, request_approval
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import (
    MembershipFactory,
    TeamFactory,
    TeamMemberFactory,
    WorkspaceFactory,
)
from apps.workspaces.gateways import team_gateway
from core import request_credential


@dataclass(frozen=True)
class Place:
    workspace_id: int
    owner: int
    member: int

    def board(
        self, name: str, visibility: BoardVisibility = BoardVisibility.WORKSPACE
    ) -> tuple[int, list[int]]:
        """A new board, created by the member, and its columns (To do,
        Doing, Done)."""
        board = create_board.execute(
            self.workspace_id,
            BoardData(name=name, visibility=visibility),
            actor=Actor.person(self.member),
        )
        return board.pk, [column.pk for column in column_gateway.list_columns(board.pk)]

    def card(self, board_id: int, by: Actor) -> int:
        first = column_gateway.list_columns(board_id)[0].pk
        task = create_task.execute(self.workspace_id, first, TaskData(title="Card"), actor=by)
        return task.pk

    def move(self, task_id: int, column_id: int, by: Actor) -> None:
        move_task.execute(self.workspace_id, task_id, column_id, actor=by)

    @property
    def as_owner(self) -> Viewer:
        return Viewer(self.workspace_id, person_id=self.owner)


def a_place() -> Place:
    workspace_id = WorkspaceFactory.create().pk
    owner = MembershipFactory.create(
        workspace_id=workspace_id, role=Role.OWNER, user__first_name="Olga"
    ).user_id
    member = MembershipFactory.create(
        workspace_id=workspace_id, role=Role.MEMBER, user__first_name="Mia"
    ).user_id
    return Place(workspace_id, owner, member)


@pytest.mark.integration
@pytest.mark.django_db
class TestScope:
    def test_an_owner_reports_on_every_board_not_archived(self) -> None:
        place = a_place()
        # Private, and the Owner is not on it: an Owner opens it anyway.
        secret, _ = place.board("Secret", BoardVisibility.PRIVATE)
        plans, _ = place.board("Plans")
        old, _ = place.board("Old")
        board_gateway.set_archived(old, Actor.person(place.owner))
        other = a_place()
        other.board("Theirs")

        report = get_work_report.execute(place.as_owner)

        assert [(b.id, b.name, b.private) for b in report.boards] == [
            (plans, "Plans", False),
            (secret, "Secret", True),
        ]

    def test_one_board_of_the_scope(self) -> None:
        place = a_place()
        place.board("Plans")
        ops, columns = place.board("Ops")

        report = get_work_report.execute(place.as_owner, board_id=ops)

        assert [(b.id, b.done_column_id, b.done_column_name) for b in report.boards] == [
            (ops, columns[-1], "Done")
        ]

    def test_a_board_out_of_the_scope_is_not_found(self) -> None:
        place = a_place()
        archived, _ = place.board("Old")
        board_gateway.set_archived(archived, Actor.person(place.owner))
        theirs, _ = a_place().board("Theirs")

        for board_id in (archived, theirs, 999_999):
            with pytest.raises(BoardNotFound, match=rf"^Board {board_id} not found"):
                get_work_report.execute(place.as_owner, board_id=board_id)

    def test_a_person_gone_from_the_workspace_is_refused(self) -> None:
        place = a_place()
        gone = Viewer(place.workspace_id, person_id=MembershipFactory.create().user_id)

        with pytest.raises(ReportsNotAllowed, match=r"^Reports are for the workspace's people"):
            get_work_report.execute(gone)

    def test_an_owner_of_another_workspace_is_refused(self) -> None:
        place = a_place()

        with pytest.raises(ReportsNotAllowed):
            get_work_report.execute(Viewer(a_place().workspace_id, person_id=place.owner))

    def test_an_agent_token_is_refused(self) -> None:
        place = a_place()
        plans, _ = place.board("Plans")
        agent = AgentFactory.create(board_id=plans)

        with pytest.raises(ReportsNotAllowed):
            get_work_report.execute(Viewer(place.workspace_id, agent_id=agent.pk))

    def test_a_credential_with_no_person_is_refused(self) -> None:
        with pytest.raises(ReportsNotAllowed):
            get_work_report.execute(Viewer(a_place().workspace_id))

    def test_only_7_30_or_90_days(self) -> None:
        with pytest.raises(InvalidReportPeriod):
            get_work_report.execute(a_place().as_owner, days=14)


@dataclass(frozen=True)
class Teams:
    place: Place
    leader: int
    growth_team: int
    growth: int
    growth_private: int
    dev: int
    open_board: int
    added_to: int

    @property
    def as_leader(self) -> Viewer:
        return Viewer(self.place.workspace_id, person_id=self.leader)


def teams() -> Teams:
    """A leader of Growth, in the Dev team without leading it, on a
    private board they were added to: the leader reports on Growth's
    boards only (K400.3)."""
    place = a_place()
    leader = MembershipFactory.create(
        workspace_id=place.workspace_id, role=Role.MEMBER, user__first_name="Lia"
    ).user_id
    growth_team = TeamFactory.create(workspace_id=place.workspace_id)
    dev_team = TeamFactory.create(workspace_id=place.workspace_id)
    TeamMemberFactory.create(team=growth_team, person_id=leader, is_leader=True)
    TeamMemberFactory.create(team=dev_team, person_id=leader)
    growth, _ = place.board("Growth")
    board_access_gateway.set_access(growth, BoardVisibility.TEAM, growth_team.pk)
    growth_private, _ = place.board("Growth secret", BoardVisibility.PRIVATE)
    board_access_gateway.set_access(growth_private, BoardVisibility.PRIVATE, growth_team.pk)
    dev, _ = place.board("Dev")
    board_access_gateway.set_access(dev, BoardVisibility.TEAM, dev_team.pk)
    open_board, _ = place.board("Open")
    added_to, _ = place.board("Added", BoardVisibility.PRIVATE)
    board_access_gateway.add_member(added_to, leader)
    return Teams(place, leader, growth_team.pk, growth, growth_private, dev, open_board, added_to)


@pytest.mark.integration
@pytest.mark.django_db
class TestLeaderScope:
    def test_a_leader_reports_on_their_teams_boards_and_the_others_they_open(self) -> None:
        """K415: the boards of the teams they lead, plus the boards they open
        as a member (Dev's, the Workspace one, the Private one they were
        added to); not a Private board they are not on."""
        t = teams()
        secret, _ = t.place.board("Secret", BoardVisibility.PRIVATE)

        report = get_work_report.execute(t.as_leader)

        assert {b.id for b in report.boards} == {
            t.growth,
            t.growth_private,
            t.dev,
            t.open_board,
            t.added_to,
        }
        assert secret not in {b.id for b in report.boards}
        assert report.scope is ReportScope.TEAMS
        with pytest.raises(BoardNotFound):
            get_work_report.execute(t.as_leader, board_id=secret)

    def test_a_leader_sees_everyone_on_their_teams_boards_and_only_themselves_elsewhere(
        self,
    ) -> None:
        """K415: Mia works on Growth (led) and Dev (a member's board); Lia's
        report counts Mia on Growth only, Lia herself everywhere, and the
        boards' numbers whole."""
        t = teams()
        mia, lia = Actor.person(t.place.member), Actor.person(t.leader)
        for board_id, by in ((t.growth, mia), (t.dev, mia), (t.dev, lia)):
            done = column_gateway.list_columns(board_id)[-1].pk
            t.place.move(t.place.card(board_id, by), done, by)

        report = get_work_report.execute(t.as_leader)

        delivered = {b.id: b.delivered for b in report.boards}
        assert (delivered[t.growth], delivered[t.dev]) == (1, 2)
        rows = {
            row.name: (row.delivered, [b.id for b in row.boards]) for row in report.contributors
        }
        assert rows == {"Mia": (1, [t.growth]), "Lia": (1, [t.dev])}

    def test_an_owner_who_leads_a_team_still_reports_on_every_board(self) -> None:
        t = teams()
        TeamMemberFactory.create(team_id=t.growth_team, person_id=t.place.owner, is_leader=True)

        report = get_work_report.execute(t.place.as_owner)

        assert {b.id for b in report.boards} == {
            t.growth,
            t.growth_private,
            t.dev,
            t.open_board,
            t.added_to,
        }
        assert report.scope is ReportScope.WORKSPACE

    def test_who_stops_leading_reports_as_a_member(self) -> None:
        t = teams()
        team_gateway.set_leader(t.growth_team, t.leader, False)

        report = get_work_report.execute(t.as_leader)

        # Still in Growth and Dev, on the board she was added to; Growth's
        # Private board was hers only as its leader.
        assert report.scope is ReportScope.MEMBER
        assert {b.id for b in report.boards} == {t.growth, t.dev, t.open_board, t.added_to}

    def test_a_leader_in_another_workspace_is_refused_there(self) -> None:
        t = teams()

        with pytest.raises(ReportsNotAllowed):
            get_work_report.execute(Viewer(a_place().workspace_id, person_id=t.leader))


def a_growth_member(t: Teams) -> Viewer:
    """Ned, a plain member of Growth."""
    ned = MembershipFactory.create(workspace_id=t.place.workspace_id, role=Role.MEMBER).user_id
    TeamMemberFactory.create(team_id=t.growth_team, person_id=ned)
    return Viewer(t.place.workspace_id, person_id=ned)


@pytest.mark.integration
@pytest.mark.django_db
class TestMemberScope:
    def test_a_member_reports_on_the_boards_they_open_not_archived(self) -> None:
        t = teams()
        ned = a_growth_member(t)
        old, _ = t.place.board("Old")
        board_gateway.set_archived(old, Actor.person(t.place.owner))

        report = get_work_report.execute(ned)

        # Growth's Team board and the Workspace one; not Growth's Private
        # board (he does not lead Growth), Dev's, nor a Private one he was
        # not added to (K395, K398).
        assert report.scope is ReportScope.MEMBER
        assert {b.id for b in report.boards} == {t.growth, t.open_board}

    def test_a_member_sees_the_whole_board_but_only_their_own_row(self) -> None:
        place = a_place()
        plans, (_, doing, done) = place.board("Plans")
        mia, olga = Actor.person(place.member), Actor.person(place.owner)
        hers = place.card(plans, mia)
        place.move(hers, doing, mia)
        theirs = place.card(plans, olga)
        place.move(theirs, done, olga)

        report = get_work_report.execute(Viewer(place.workspace_id, person_id=place.member))

        assert (report.totals.delivered, report.totals.worked) == (1, 2)
        assert [(row.id, row.name, row.worked) for row in report.contributors] == [
            (place.member, "Mia", 1)
        ]
        assert [(b.name, b.worked) for b in report.contributors[0].boards] == [("Plans", 1)]

    def test_a_board_the_member_does_not_open_is_not_found(self) -> None:
        t = teams()
        ned = a_growth_member(t)

        assert [b.id for b in get_work_report.execute(ned, board_id=t.growth).boards] == [t.growth]
        for board_id in (t.growth_private, t.dev, t.added_to):
            with pytest.raises(BoardNotFound):
                get_work_report.execute(ned, board_id=board_id)


@pytest.mark.integration
@pytest.mark.django_db
class TestNumbers:
    def test_delivered_created_worked_and_who(self) -> None:
        place = a_place()
        plans, (_, doing, done) = place.board("Plans")
        mia = Actor.person(place.member)
        delivered = place.card(plans, mia)
        place.move(delivered, doing, mia)
        place.move(delivered, done, Actor.person(place.owner))
        worked = place.card(plans, mia)
        place.move(worked, doing, mia)
        place.card(plans, mia)

        report = get_work_report.execute(place.as_owner, days=30)

        board = report.boards[0]
        assert (board.delivered, board.created, board.worked) == (1, 3, 2)
        assert (board.in_progress_now, board.in_progress_quiet) == (1, 0)
        assert len(board.delivered_by_day) == 30
        assert board.delivered_by_day[-1].count == 1
        assert report.period.days == 30
        assert [(c.name, c.delivered, c.worked) for c in report.contributors] == [
            ("Mia", 1, 2),
            ("Olga", 1, 1),
        ]

    def test_who_acted_on_a_delivered_card_before_the_period_counts(self) -> None:
        place = a_place()
        plans, (_, _, done) = place.board("Plans")
        task_id = place.card(plans, Actor.person(place.member))
        quiet_for(task_id, timedelta(days=40))
        place.move(task_id, done, Actor.person(place.owner))

        report = get_work_report.execute(place.as_owner)

        assert report.totals.created == 0
        # Mia counts for the delivery, not for the work: she acted before the period.
        assert [(c.name, c.delivered, c.worked) for c in report.contributors] == [
            ("Olga", 1, 1),
            ("Mia", 1, 0),
        ]

    def test_an_agent_counts_for_whose_connection_it_acted_through(self) -> None:
        place = a_place()
        plans, (_, doing, _) = place.board("Plans")
        agent = AgentFactory.create(board_id=plans)
        token = workspace_token_gateway.create_token(
            place.workspace_id, "Claude", "sym_ws_x", "hash-k400", place.member
        )
        task_id = place.card(plans, Actor.person(place.owner))
        auth = AuthContext.for_oauth(place.workspace_id, token.pk, person_id=place.member)
        with request_credential.bound(auth):
            place.move(task_id, doing, Actor.agent(agent.pk))
        other = place.card(plans, Actor.person(place.owner))
        # An agent token is the agent itself: nobody's connection.
        with request_credential.bound(AuthContext.for_agent_token(place.workspace_id, 1, agent.pk)):
            place.move(other, doing, Actor.agent(agent.pk))

        report = get_work_report.execute(place.as_owner)

        assert [(c.kind, c.name, c.worked) for c in report.contributors] == [
            (ContributorKind.PERSON, "Olga", 2),
            (ContributorKind.PERSON, "Mia", 1),
            (ContributorKind.NONE, NO_PERSON, 1),
        ]

    def test_quiet_cards_and_requests_waiting_on_a_person(self) -> None:
        place = a_place()
        plans, (_, doing, _) = place.board("Plans")
        agent = AgentFactory.create(board_id=plans)
        task_id = place.card(plans, Actor.person(place.owner))
        place.move(task_id, doing, Actor.person(place.owner))
        request_approval.execute(
            Actor.agent(agent.pk), place.workspace_id, task_id, "Ship it?", None, "k400-ask"
        )
        for entry in activity_gateway.list_newest(task_id, 50):
            rewrite_time(entry.pk, timezone.now() - timedelta(days=10))

        report = get_work_report.execute(place.as_owner)

        assert (report.totals.in_progress_now, report.totals.in_progress_quiet) == (1, 1)
        assert (report.totals.waiting_now, report.totals.worked) == (1, 0)

    def test_the_time_in_each_column(self) -> None:
        """K407: a passage that began before the period and left in it
        counts, by its exit; the card still in a column is in its "now"."""
        place = a_place()
        _, (todo, doing, done) = place.board("Plans")
        mia = Actor.person(place.member)
        task = create_task.execute(place.workspace_id, todo, TaskData(title="Card"), actor=mia)
        task_id = task.pk
        place.move(task_id, doing, mia)
        created, moved = activity_gateway.list_newest(task_id, 50)[:2]
        rewrite_time(created.pk, timezone.now() - timedelta(days=40))
        rewrite_time(moved.pk, timezone.now() - timedelta(hours=3))

        board = get_work_report.execute(place.as_owner, days=7).boards[0]

        assert [stage.column_id for stage in board.stages] == [todo, doing, done]
        first, middle, last = board.stages
        assert first.stats is not None and first.stats.passages == 1
        assert first.stats.median_seconds == pytest.approx(40 * 86400 - 3 * 3600, abs=10)
        assert middle.now.count == 1
        assert middle.now.oldest is not None
        assert (middle.now.oldest.task_id, middle.now.oldest.key) == (task_id, task.key)
        assert middle.now.oldest.age_seconds == pytest.approx(3 * 3600, abs=10)
        assert last.stats is None
        assert board.bottleneck_column_id is None

    def test_without_stages_skips_the_time_in_each_column(self) -> None:
        """K407.2: the Reports page's other views do not pay for its reads."""
        place = a_place()
        place.board("Plans")

        def run(with_stages: bool) -> tuple[int, int]:
            with CaptureQueriesContext(connection) as captured:
                report = get_work_report.execute(place.as_owner, with_stages=with_stages)
            return len(report.boards[0].stages), len(captured)

        stages, queries = run(with_stages=True)
        assert run(with_stages=False) == (0, queries - 2)
        assert stages == 3

    def test_a_constant_number_of_queries(self) -> None:
        def queries(place: Place) -> int:
            with CaptureQueriesContext(connection) as captured:
                get_work_report.execute(place.as_owner)
            return len(captured)

        small = a_place()
        board_id, (_, doing, done) = small.board("Plans")
        small.move(
            small.card(board_id, Actor.person(small.member)), done, Actor.person(small.owner)
        )

        big = a_place()
        for name in ("A", "B", "C"):
            board_id, (_, doing, done) = big.board(name)
            for column in (doing, done, doing):
                # A new person on each card: no query per person either.
                person = MembershipFactory.create(workspace_id=big.workspace_id).user_id
                card = big.card(board_id, Actor.person(person))
                big.move(card, column, Actor.person(big.owner))

        assert queries(big) == queries(small)

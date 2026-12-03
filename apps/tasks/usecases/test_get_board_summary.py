from datetime import timedelta

import pytest
from pytest_django import DjangoAssertNumQueries

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.usecases import create_board, list_columns
from apps.tasks._stalled_helpers import quiet_for
from apps.tasks._status_via_helpers import oauth_auth
from apps.tasks.domain.board_summaries import AttentionAgent, BlockedCard, ColumnCount
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.statuses import AgentStatus, StatusVia, ViaKind
from apps.tasks.domain.unattended import UNATTENDED_AFTER, Unattended, Wait
from apps.tasks.usecases import (
    add_comment,
    archive_task,
    assign_task,
    create_task,
    get_board_summary,
    get_board_version,
    get_task,
    move_task,
    request_approval,
    set_agent_status,
    set_task_dependencies,
)
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory, a_person
from core import request_credential


class Board:
    """A board with its three template columns (To do, Doing, Done)
    and one agent of it."""

    def __init__(self) -> None:
        self.workspace_id = WorkspaceFactory.create().id
        self.board = create_board.execute(self.workspace_id, BoardData(name="Sales"))
        self.id = self.board.id
        self.agent = AgentFactory.create(board=self.board)
        self.actor = Actor.agent(self.agent.id)
        self.columns = [c.id for c in list_columns.execute(self.workspace_id, self.id)]

    def task(self, title: str = "Card", column: int = 0) -> int:
        return create_task.execute(
            self.workspace_id, self.columns[column], TaskData(title=title), actor=a_person()
        ).id

    def assign(self, task_id: int) -> None:
        assign_task.execute(self.workspace_id, task_id, self.actor, actor=a_person())

    def status(self, task_id: int, status: AgentStatus) -> None:
        set_agent_status.execute(self.actor, task_id, status)

    def summary(self) -> get_board_summary.BoardSummary:
        return get_board_summary.execute(self.workspace_id, self.id)


@pytest.fixture
def board(db: None) -> Board:
    return Board()


@pytest.mark.integration
@pytest.mark.django_db
class TestGetBoardSummary:
    def test_counts_the_cards_of_each_column_leaving_out_archived_ones(self, board: Board) -> None:
        board.task()
        board.task()
        board.task(column=2)
        archive_task.execute(board.workspace_id, board.task(), actor=a_person())

        summary = board.summary()

        assert (summary.board_id, summary.board_name) == (board.id, "Sales")
        assert summary.columns == (
            ColumnCount(board.columns[0], "To do", 2),
            ColumnCount(board.columns[1], "Doing", 0),
            ColumnCount(board.columns[2], "Done", 1),
        )

    def test_version_and_cursor_are_those_of_get_board_version(self, board: Board) -> None:
        board.task()

        summary = board.summary()
        version = get_board_version.execute(board.workspace_id, board.id)

        assert (summary.version, summary.cursor) == (version.version, version.cursor)

    def test_lists_the_cards_that_need_attention_most_urgent_first(self, board: Board) -> None:
        quiet = board.task("Quiet")
        board.assign(quiet)
        working = board.task("Working")
        board.assign(working)
        board.status(working, AgentStatus.WORKING)
        stalled = board.task("Stalled")
        board.assign(stalled)
        member = MembershipFactory.create(workspace_id=board.workspace_id).user_id
        assign_task.execute(board.workspace_id, stalled, Actor.person(member), actor=a_person())
        board.status(stalled, AgentStatus.WORKING)
        quiet_for(stalled, timedelta(minutes=40))
        asking = board.task("Asking", column=1)
        board.assign(asking)
        request_approval.execute(board.actor, board.workspace_id, asking, "Ship?", None, "e1")

        summary = board.summary()

        assert [(c.id, c.title, c.stalled, c.waiting) for c in summary.attention] == [
            (stalled, "Stalled", True, False),
            (asking, "Asking", False, True),
            (working, "Working", False, False),
        ]
        first = summary.attention[0]
        assert (first.key, first.column_id) == ("S3", board.columns[0])
        assert first.agents == (
            AttentionAgent(board.agent.id, board.agent.name, AgentStatus.WORKING),
        )
        assert summary.attention_more == 0

    def test_last_agent_activity_is_the_newest_agent_entry_archived_cards_included(
        self, board: Board
    ) -> None:
        task_id = board.task()
        board.assign(task_id)
        entry = add_comment.execute(board.workspace_id, task_id, "Done", actor=board.actor)
        add_comment.execute(board.workspace_id, task_id, "Thanks", actor=a_person())
        archive_task.execute(board.workspace_id, task_id, actor=a_person())

        assert board.summary().last_agent_activity_at == entry.created_at

    def test_a_board_no_agent_ever_worked_on_is_idle_since_its_creation(self, board: Board) -> None:
        board.task()

        summary = board.summary()

        assert summary.last_agent_activity_at is None
        assert summary.unattended == Unattended(board.board.created_at)

    def test_recent_agent_activity_and_nothing_waiting_is_attended(self, board: Board) -> None:
        task_id = board.task()
        board.assign(task_id)
        board.status(task_id, AgentStatus.STOPPED)

        assert board.summary().unattended is None

    def test_a_person_unanswered_for_3_hours_lists_the_card_apart(self, board: Board) -> None:
        # K346: the card waits for an agent; the board's agents, who wrote
        # on another card a minute ago, are still attending it.
        asked = board.task()
        board.assign(asked)
        board.status(asked, AgentStatus.STOPPED)
        add_comment.execute(board.workspace_id, asked, "Any news?", actor=a_person())
        since = quiet_for(asked, timedelta(hours=3))
        done = board.task(column=2)
        board.assign(done)
        add_comment.execute(board.workspace_id, done, "Thanks", actor=a_person())
        quiet_for(done, timedelta(hours=3))
        busy = board.task()
        board.assign(busy)
        board.status(busy, AgentStatus.STOPPED)

        summary = board.summary()

        assert summary.unattended is None
        key = get_task.execute(board.workspace_id, asked).key
        assert (summary.waiting_for_agent, summary.waiting_for_agent_more) == (
            (Wait(asked, key, since),),
            0,
        )

    def test_moving_the_card_to_the_last_column_ends_the_wait(self, board: Board) -> None:
        asked = board.task()
        board.assign(asked)
        quiet_for(asked, timedelta(hours=3))
        move_task.execute(board.workspace_id, asked, board.columns[2], actor=a_person())
        quiet_for(asked, timedelta(hours=3))
        other = board.task()
        board.assign(other)
        board.status(other, AgentStatus.STOPPED)

        summary = board.summary()
        assert (summary.unattended, summary.waiting_for_agent) == (None, ())

    def test_names_when_a_wait_will_cross_2_hours(self, board: Board) -> None:
        # K180: time alone makes a card wait; the open board asks then.
        asked = board.task()
        board.assign(asked)
        board.status(asked, AgentStatus.STOPPED)
        add_comment.execute(board.workspace_id, asked, "Any news?", actor=a_person())
        since = quiet_for(asked, timedelta(minutes=30))

        summary = board.summary()

        assert (summary.unattended, summary.waiting_for_agent) == (None, ())
        assert summary.changes_at == since + UNATTENDED_AFTER

    def test_lists_the_blocked_cards_with_what_blocks_them(self, board: Board) -> None:
        building = board.task("Build", column=1)
        shipped = board.task("Spec", column=2)
        waiting = board.task("Ship")
        ready = board.task("Docs")
        set_task_dependencies.execute(
            board.workspace_id, waiting, [shipped, building], actor=a_person()
        )
        set_task_dependencies.execute(board.workspace_id, ready, [shipped], actor=a_person())
        archived = board.task("Old")
        set_task_dependencies.execute(board.workspace_id, archived, [building], actor=a_person())
        archive_task.execute(board.workspace_id, archived, actor=a_person())

        summary = board.summary()

        # S1 Build is in Doing, S2 Spec in Done: only S3 Ship waits, on S1.
        assert summary.blocked == (BlockedCard(waiting, "S3", board.columns[0], ("S1",)),)
        assert summary.blocked_more == 0

    def test_a_board_of_another_workspace_is_not_found(self, board: Board) -> None:
        with pytest.raises(BoardNotFound):
            get_board_summary.execute(WorkspaceFactory.create().id, board.id)

    def test_reads_a_constant_number_of_queries(
        self, board: Board, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        def add_working_cards(count: int) -> None:
            for _ in range(count):
                task_id = board.task()
                board.assign(task_id)
                board.status(task_id, AgentStatus.WORKING)

        add_working_cards(3)
        # K257.4: one is the version's card fields (get_board_version).
        with django_assert_num_queries(12):
            assert len(board.summary().attention) == 3
        add_working_cards(27)
        with django_assert_num_queries(12):
            assert len(board.summary().attention) == 25


@pytest.mark.integration
@pytest.mark.django_db
class TestStatusVia:
    """K240: each agent needing attention says whose connection runs it."""

    def test_a_working_agent_names_the_person_of_its_connection(self, board: Board) -> None:
        task_id = board.task()
        board.assign(task_id)
        ana = UserFactory.create(first_name="Ana", last_name="Souza")
        with request_credential.bound(oauth_auth(board.workspace_id, ana.pk)):
            board.status(task_id, AgentStatus.WORKING)

        [card] = board.summary().attention

        assert card.agents == (
            AttentionAgent(
                board.agent.id,
                board.agent.name,
                AgentStatus.WORKING,
                StatusVia(ViaKind.PERSON, "Ana Souza"),
            ),
        )

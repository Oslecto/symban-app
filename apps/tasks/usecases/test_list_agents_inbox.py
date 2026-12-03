from collections.abc import Iterator
from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone
from pytest_django import DjangoAssertNumQueries

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.usecases import create_board, list_columns
from apps.tasks._mention_helpers import token
from apps.tasks.domain.changes import SETTLING_WINDOW
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.inbox import AgentInterest, AgentsInboxPage, InboxKind
from apps.tasks.factories import TaskAssigneeFactory
from apps.tasks.usecases import (
    add_comment,
    answer_approval,
    assign_task,
    create_task,
    list_agents_inbox,
    request_approval,
)
from apps.workspaces.factories import WorkspaceFactory, a_person
from core.rich_text import MentionRef


@pytest.fixture
def clock() -> Iterator[mock.MagicMock]:
    """`now` as list_agents_inbox sees it; a day ahead by default, so every
    entry is settled."""
    with mock.patch("apps.tasks.usecases.list_agents_inbox.now") as now:
        now.return_value = timezone.now() + timedelta(days=1)
        yield now


class Board:
    """A board of a workspace with agents `a` and `b`, `a` assigned to
    `task_a` and `b` to `task_b`."""

    def __init__(self, workspace_id: int, name: str = "Sales") -> None:
        self.workspace_id = workspace_id
        self.person = a_person()
        self.board = create_board.execute(workspace_id, BoardData(name=name))
        self.column = list_columns.execute(workspace_id, self.board.id)[0]
        self.a = AgentFactory.create(board=self.board)
        self.b = AgentFactory.create(board=self.board)
        self.task_a = self.task("A's")
        self.task_b = self.task("B's")
        self.assign(self.task_a, self.a.id)
        self.assign(self.task_b, self.b.id)

    def task(self, title: str) -> int:
        return create_task.execute(
            self.workspace_id, self.column.id, TaskData(title=title), actor=self.person
        ).id

    def assign(self, task_id: int, agent_id: int) -> None:
        assign_task.execute(self.workspace_id, task_id, Actor.agent(agent_id), actor=self.person)

    def comment(self, task_id: int, text: str, actor: Actor | None = None) -> int:
        return add_comment.execute(self.workspace_id, task_id, text, actor=actor or self.person).id

    def read(self, since: int | None, limit: int = 50) -> AgentsInboxPage:
        return list_agents_inbox.execute(self.workspace_id, self.board.id, since=since, limit=limit)

    def head(self) -> int:
        return self.read(since=None).cursor


@pytest.fixture
def board(db: None) -> Board:
    return Board(WorkspaceFactory.create().id)


def mention(agent_id: int) -> str:
    return token(MentionRef("agent", agent_id))


def seen(page: AgentsInboxPage) -> list[tuple[int, list[tuple[int, str]]]]:
    return [
        (e.change.entry.id, [(a.agent_id, a.kind.value) for a in e.for_agents])
        for e in page.entries
    ]


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("clock")
class TestListAgentsInbox:
    def test_lists_each_entry_once_with_every_agent_it_concerns(self, board: Board) -> None:
        since = board.head()
        both = board.comment(board.task_b, f"{mention(board.a.id)} see this")
        request = request_approval.execute(
            Actor.agent(board.a.id), board.workspace_id, board.task_a, "Ship?", None, "ask-1"
        )
        answer_approval.execute(board.person, board.workspace_id, request.id, True, "Go")
        new = board.task("New")
        board.assign(new, board.b.id)

        page = board.read(since)

        assert seen(page)[0] == (both, [(board.a.id, "mention"), (board.b.id, "comment")])
        assert [e.for_agents for e in page.entries[1:]] == [
            (AgentInterest(board.a.id, InboxKind.APPROVAL_ANSWERED),),
            (AgentInterest(board.b.id, InboxKind.ASSIGNED),),
        ]
        assert (page.cursor, page.has_more) == (page.entries[-1].change.entry.id, False)

    def test_the_author_is_left_out_and_an_entry_only_it_cared_about_too(
        self, board: Board
    ) -> None:
        since = board.head()
        own = board.comment(board.task_a, "Note to self", actor=Actor.agent(board.a.id))
        to_b = board.comment(
            board.task_a, f"{mention(board.b.id)} yours", actor=Actor.agent(board.a.id)
        )

        page = board.read(since)

        assert seen(page) == [(to_b, [(board.b.id, "mention")])]
        assert own < to_b == page.cursor

    def test_the_cursor_moves_past_an_entry_left_out(self, board: Board) -> None:
        since = board.head()
        own = board.comment(board.task_a, "Note to self", actor=Actor.agent(board.a.id))

        page = board.read(since)

        assert (page.entries, page.cursor, page.has_more) == ((), own, False)

    def test_never_shows_another_board_of_the_workspace(self, board: Board) -> None:
        other = Board(board.workspace_id, name="Growth")
        # An agent of the other board on this board's task, written before
        # K57.3 refused that: still not this board's to see.
        TaskAssigneeFactory.create(task_id=board.task_a, agent=other.b)
        since = board.head()
        theirs = other.comment(other.task_a, f"{mention(other.b.id)} on Growth")
        on_mine = board.comment(board.task_a, f"{mention(board.b.id)} here")

        page = board.read(since)

        assert seen(page) == [(on_mine, [(board.a.id, "comment"), (board.b.id, "mention")])]
        assert seen(other.read(since)) == [
            (theirs, [(other.a.id, "comment"), (other.b.id, "mention")])
        ]

    def test_without_since_it_lists_nothing_and_returns_the_newest_cursor(
        self, board: Board
    ) -> None:
        comment = board.comment(board.task_a, "Before")

        assert board.read(since=None) == AgentsInboxPage(entries=(), cursor=comment, has_more=False)

    def test_pages_by_limit(self, board: Board) -> None:
        since = board.head()
        first = board.comment(board.task_a, "One")
        second = board.comment(board.task_b, "Two")

        page = board.read(since, limit=1)

        assert ([e.change.entry.id for e in page.entries], page.cursor, page.has_more) == (
            [first],
            first,
            True,
        )
        assert [e.change.entry.id for e in board.read(page.cursor).entries] == [second]

    def test_the_cursor_stays_before_an_entry_younger_than_the_settling_window(
        self, board: Board, clock: mock.MagicMock
    ) -> None:
        since = board.head()
        fresh = board.comment(board.task_a, "Fresh")
        clock.return_value = timezone.now() + SETTLING_WINDOW / 2

        page = board.read(since)

        assert ([e.change.entry.id for e in page.entries], page.cursor) == ([fresh], since)

    def test_replay_reading_twice_returns_the_same_page(self, board: Board) -> None:
        since = board.head()
        board.comment(board.task_a, f"{mention(board.b.id)} once")

        assert board.read(since) == board.read(since)
        assert len(board.read(since).entries) == 1

    def test_a_board_of_another_workspace_is_not_found(self, board: Board) -> None:
        stranger = Board(WorkspaceFactory.create().id)

        with pytest.raises(BoardNotFound):
            list_agents_inbox.execute(board.workspace_id, stranger.board.id, since=0, limit=50)

    @pytest.mark.parametrize("agents", [2, 5])
    def test_queries_do_not_grow_with_the_agents(
        self, board: Board, agents: int, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        extra = [AgentFactory.create(board=board.board) for _ in range(agents - 2)]
        everyone = [board.a, board.b, *extra]
        for agent in extra:
            board.assign(board.task_a, agent.id)
        since = board.head()
        text = " ".join(mention(agent.id) for agent in everyone)
        board.comment(board.task_a, text)
        board.comment(board.task_b, text)

        with django_assert_num_queries(4):
            page = board.read(since)

        assert [len(e.for_agents) for e in page.entries] == [agents, agents]

from collections.abc import Iterator
from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.usecases import create_board, list_columns
from apps.tasks._activity_helpers import rewrite_time
from apps.tasks._mention_helpers import token
from apps.tasks.domain.changes import SETTLING_WINDOW
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import WaitingAgentNotFound
from apps.tasks.domain.inbox import InboxPage, inbox_kind
from apps.tasks.factories import TaskAssigneeFactory
from apps.tasks.usecases import (
    add_comment,
    answer_approval,
    assign_task,
    create_task,
    list_my_inbox,
    move_task,
    request_approval,
    update_task,
)
from apps.workspaces.factories import WorkspaceFactory, a_person
from core.rich_text import MentionRef

LATER = timedelta(days=1)


@pytest.fixture
def clock() -> Iterator[mock.MagicMock]:
    """`now` as list_my_inbox sees it; a day ahead by default, so every
    entry is settled."""
    with mock.patch("apps.tasks.usecases.list_my_inbox.now") as now:
        now.return_value = timezone.now() + LATER
        yield now


class Inbox:
    """A workspace with two boards; agent `me` on the first, assigned to
    `mine`; `other`, another agent of that board, assigned to `theirs`."""

    def __init__(self) -> None:
        self.workspace_id = WorkspaceFactory.create().id
        self.person = a_person()
        self.board = create_board.execute(self.workspace_id, BoardData(name="Sales"))
        self.me = AgentFactory.create(board=self.board)
        self.other = AgentFactory.create(board=self.board)
        self.column, self.done = list_columns.execute(self.workspace_id, self.board.id)[:2]
        self.mine = self.task("Mine")
        self.theirs = self.task("Theirs")
        self.assign(self.mine, self.me.id)
        self.assign(self.theirs, self.other.id)

    def task(self, title: str, column_id: int | None = None) -> int:
        return create_task.execute(
            self.workspace_id, column_id or self.column.id, TaskData(title=title), actor=self.person
        ).id

    def assign(self, task_id: int, agent_id: int) -> None:
        assign_task.execute(self.workspace_id, task_id, Actor.agent(agent_id), actor=self.person)

    def comment(self, task_id: int, text: str, actor: Actor | None = None) -> int:
        return add_comment.execute(self.workspace_id, task_id, text, actor=actor or self.person).id

    def ask(self, agent_id: int, task_id: int) -> int:
        return request_approval.execute(
            Actor.agent(agent_id), self.workspace_id, task_id, "Ship it?", None, f"ask-{task_id}"
        ).id

    def answer(self, request_id: int, approve: bool, text: str) -> None:
        answer_approval.execute(self.person, self.workspace_id, request_id, approve, text)

    def read(self, since: int | None, limit: int = 50, agent_id: int | None = None) -> InboxPage:
        return list_my_inbox.execute(
            self.workspace_id, agent_id or self.me.id, since=since, limit=limit
        )

    def head(self) -> int:
        return self.read(since=None).cursor


@pytest.fixture
def inbox(db: None) -> Inbox:
    return Inbox()


def kinds(page: InboxPage) -> list[tuple[str, int, str]]:
    return [(i.entry.kind.value, i.task.id, i.entry.text) for i in page.items]


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("clock")
class TestListMyInbox:
    def test_lists_what_others_did_that_concerns_the_agent_oldest_first(self, inbox: Inbox) -> None:
        since = inbox.head()
        mine_request = inbox.ask(inbox.me.id, inbox.mine)
        inbox.answer(mine_request, approve=True, text="Go")
        theirs_request = inbox.ask(inbox.other.id, inbox.theirs)
        inbox.answer(theirs_request, approve=False, text="Not theirs")
        inbox.comment(inbox.mine, "Look here")
        inbox.comment(inbox.mine, "My own note", actor=Actor.agent(inbox.me.id))
        inbox.comment(inbox.theirs, "Not my card")
        move_task.execute(inbox.workspace_id, inbox.mine, inbox.done.id, actor=inbox.person)
        new = inbox.task("New")
        inbox.assign(new, inbox.me.id)
        inbox.assign(new, inbox.other.id)

        page = inbox.read(since)

        assert kinds(page) == [
            ("approved", inbox.mine, "Go"),
            ("comment", inbox.mine, "Look here"),
            ("assigned", new, ""),
        ]
        assert page.cursor == page.items[-1].entry.id
        assert page.has_more is False

    def test_a_reply_is_an_answer_too(self, inbox: Inbox) -> None:
        since = inbox.head()
        inbox.answer(inbox.ask(inbox.me.id, inbox.mine), approve=False, text="Use B")

        assert kinds(inbox.read(since)) == [("replied", inbox.mine, "Use B")]

    def test_covers_every_board_of_the_workspace(self, inbox: Inbox) -> None:
        board = create_board.execute(inbox.workspace_id, BoardData(name="Ops"))
        column = list_columns.execute(inbox.workspace_id, board.id)[0]
        elsewhere = inbox.task("Elsewhere", column.id)
        agent = AgentFactory.create(board=board)
        inbox.assign(elsewhere, agent.id)
        since = inbox.head()
        inbox.comment(elsewhere, "Over here")

        page = inbox.read(since, agent_id=agent.id)

        assert kinds(page) == [("comment", elsewhere, "Over here")]

    def test_without_since_it_lists_nothing_and_returns_the_newest_cursor(
        self, inbox: Inbox
    ) -> None:
        comment = inbox.comment(inbox.mine, "Before")

        page = inbox.read(since=None)

        assert page == InboxPage(items=(), cursor=comment, has_more=False)
        inbox.comment(inbox.mine, "After")
        assert kinds(inbox.read(page.cursor)) == [("comment", inbox.mine, "After")]

    def test_since_zero_reads_from_the_start(self, inbox: Inbox) -> None:
        assert kinds(inbox.read(0)) == [("assigned", inbox.mine, "")]

    def test_pages_by_limit(self, inbox: Inbox) -> None:
        since = inbox.head()
        first = inbox.comment(inbox.mine, "One")
        inbox.comment(inbox.mine, "Two")

        page = inbox.read(since, limit=1)

        assert (kinds(page), page.cursor, page.has_more) == (
            [("comment", inbox.mine, "One")],
            first,
            True,
        )
        assert kinds(inbox.read(page.cursor)) == [("comment", inbox.mine, "Two")]

    def test_the_cursor_stays_before_an_entry_younger_than_the_settling_window(
        self, inbox: Inbox, clock: mock.MagicMock
    ) -> None:
        since = inbox.head()
        inbox.comment(inbox.mine, "Fresh")
        clock.return_value = timezone.now() + SETTLING_WINDOW / 2

        page = inbox.read(since)

        assert (kinds(page), page.cursor) == ([("comment", inbox.mine, "Fresh")], since)

    def test_the_newest_cursor_leaves_out_entries_younger_than_the_settling_window(
        self, inbox: Inbox, clock: mock.MagicMock
    ) -> None:
        settled = inbox.head()
        written = timezone.now() + LATER
        rewrite_time(inbox.comment(inbox.mine, "Fresh"), written)
        clock.return_value = written + SETTLING_WINDOW / 2

        assert inbox.read(since=None).cursor == settled

    def test_replay_reading_twice_returns_the_same_page(self, inbox: Inbox) -> None:
        since = inbox.head()
        inbox.comment(inbox.mine, "Once")

        assert inbox.read(since) == inbox.read(since)

    def test_an_agent_of_another_workspace_is_refused(self, inbox: Inbox) -> None:
        stranger = AgentFactory.create()

        with pytest.raises(WaitingAgentNotFound):
            inbox.read(0, agent_id=stranger.id)

    def test_another_workspace_entries_never_show(self, inbox: Inbox) -> None:
        since = inbox.head()
        outsider = Inbox()
        outsider.comment(outsider.mine, "Elsewhere")

        assert inbox.read(since).items == ()


def seen_by(inbox: Inbox, page: InboxPage) -> list[tuple[str, int, str]]:
    """The page as the agent `me` sees it: each item's inbox kind."""
    return [(inbox_kind(i.entry, inbox.me.id).value, i.task.id, i.entry.text) for i in page.items]


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("clock")
class TestMentions:
    def test_a_mention_in_a_comment_shows_on_any_task_once(self, inbox: Inbox) -> None:
        since = inbox.head()
        me, other = (
            token(MentionRef("agent", inbox.me.id)),
            token(MentionRef("agent", inbox.other.id)),
        )
        inbox.comment(inbox.theirs, f"{me} look")
        inbox.comment(inbox.mine, f"{me} and here")
        inbox.comment(inbox.theirs, f"{other} not you")
        inbox.comment(inbox.theirs, f"{me} note to self", actor=Actor.agent(inbox.me.id))

        assert seen_by(inbox, inbox.read(since)) == [
            ("mention", inbox.theirs, f"{me} look"),
            ("mention", inbox.mine, f"{me} and here"),
        ]

    def test_a_mention_added_to_a_description_shows(self, inbox: Inbox) -> None:
        since = inbox.head()
        me = token(MentionRef("agent", inbox.me.id))
        created = create_task.execute(
            inbox.workspace_id,
            inbox.column.id,
            TaskData(title="New", description=f"For {me}"),
            actor=inbox.person,
        ).id
        update_task.execute(
            inbox.workspace_id, inbox.theirs, TaskEdit(description=f"Ask {me}"), actor=inbox.person
        )

        assert seen_by(inbox, inbox.read(since)) == [
            ("mention", created, ""),
            ("mention", inbox.theirs, ""),
        ]

    def test_replay_of_a_mentioning_comment_is_one_item(self, inbox: Inbox) -> None:
        since = inbox.head()
        text = f"{token(MentionRef('agent', inbox.me.id))} look"
        event = agent_event(inbox.other.id, "mention-1")
        for _ in range(2):
            add_comment.execute(
                inbox.workspace_id,
                inbox.theirs,
                text,
                actor=Actor.agent(inbox.other.id),
                event=event,
            )

        assert seen_by(inbox, inbox.read(since)) == [("mention", inbox.theirs, text)]


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("clock")
class TestOnOneBoard:
    def test_a_board_narrows_the_inbox_to_its_tasks(self, inbox: Inbox) -> None:
        board = create_board.execute(inbox.workspace_id, BoardData(name="Ops"))
        elsewhere = inbox.task(
            "Elsewhere", list_columns.execute(inbox.workspace_id, board.id)[0].id
        )
        # Assigned there before K57.3 refused another board's agent.
        TaskAssigneeFactory.create(task_id=elsewhere, agent=inbox.me)
        since = inbox.head()
        inbox.comment(inbox.mine, "Here")
        inbox.comment(elsewhere, "There")

        page = list_my_inbox.execute(
            inbox.workspace_id, inbox.me.id, since=since, limit=50, board_id=inbox.board.id
        )

        assert kinds(page) == [("comment", inbox.mine, "Here")]
        assert len(inbox.read(since).items) == 2

    def test_a_board_of_another_workspace_is_not_found(self, inbox: Inbox) -> None:
        foreign = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Ops"))

        with pytest.raises(BoardNotFound):
            list_my_inbox.execute(
                inbox.workspace_id, inbox.me.id, since=0, limit=50, board_id=foreign.id
            )

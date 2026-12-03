from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest import mock

import pytest
from django.utils import timezone
from pytest_django import DjangoAssertNumQueries

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.usecases import create_board, list_columns
from apps.tasks._recipient_helpers import directed_request
from apps.tasks.domain.answered import AnsweredKey, AnsweredPage, encode_cursor
from apps.tasks.domain.changes import SETTLING_WINDOW
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import InvalidWaitingQuery, WaitingAgentNotFound
from apps.tasks.usecases import answer_approval, create_task, list_answered, request_approval
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory

AT = datetime(2026, 11, 6, 15, 42, 10, tzinfo=UTC)


@pytest.fixture
def clock() -> Iterator[mock.MagicMock]:
    """`now` as list_answered sees it; a day ahead by default, so every
    answer is settled."""
    with mock.patch("apps.tasks.usecases.list_answered.now") as now:
        now.return_value = timezone.now() + timedelta(days=1)
        yield now


class World:
    """A workspace with boards Sales and Ops, an agent of each that asks on
    its board's tasks, and the owner, a member who answers."""

    def __init__(self) -> None:
        self.workspace_id = WorkspaceFactory.create().id
        self.sales = create_board.execute(self.workspace_id, BoardData(name="Sales")).id
        self.ops = create_board.execute(self.workspace_id, BoardData(name="Ops")).id
        self.agent = {
            board: AgentFactory.create(board_id=board, name=f"Agent {board}")
            for board in (self.sales, self.ops)
        }
        user = UserFactory.create(first_name="Rita", last_name="")
        MembershipFactory.create(workspace_id=self.workspace_id, user=user)
        self.rita = Actor.person(user.pk)
        self.events = 0
        self.task_of: dict[int, tuple[int, int]] = {}

    def ask(self, board: int, question: str = "Go?", task_id: int | None = None) -> int:
        if task_id is None:
            column = list_columns.execute(self.workspace_id, board)[0]
            task_id = create_task.execute(
                self.workspace_id, column.id, TaskData(title=question), actor=self.rita
            ).id
        self.events += 1
        request_id = request_approval.execute(
            Actor.agent(self.agent[board].id),
            self.workspace_id,
            task_id,
            question,
            None,
            f"e{self.events}",
        ).pk
        self.task_of[request_id] = (board, task_id)
        return request_id

    def ask_again(self, request_id: int) -> int:
        """Supersede the request with a new one on the same task."""
        board, task_id = self.task_of[request_id]
        return self.ask(board, "Again?", task_id)

    def answer(self, request_id: int, text: str | None = None) -> datetime:
        answered = answer_approval.execute(
            self.rita, self.workspace_id, request_id, text is None, text
        )
        assert answered.answered_at is not None
        return answered.answered_at

    def read(
        self,
        board_id: int | None = None,
        agent_id: int | None = None,
        since: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> AnsweredPage:
        return list_answered.execute(
            self.workspace_id,
            board_id=board_id,
            agent_id=agent_id,
            since=since,
            cursor=cursor,
            limit=limit,
            within=None,
        )


@pytest.fixture
def world(db: None) -> World:
    return World()


def ids(page: AnsweredPage) -> list[int]:
    return [task.request.id for task in page.tasks]


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("clock")
class TestListAnswered:
    def test_lists_approved_and_replied_by_answer_time_with_who_answered(
        self, world: World
    ) -> None:
        replied = world.ask(world.sales, "Option A?")
        approved = world.ask(world.ops, "Ship?")
        world.ask(world.sales, "Still open?")
        world.ask_again(world.ask(world.sales, "Old?"))
        approved_at = world.answer(approved)
        replied_at = world.answer(replied, "Go with B.")

        page = world.read()

        assert ids(page) == [approved, replied]
        second = page.tasks[1]
        assert (second.board_id, second.board_name, second.task_title) == (
            world.sales,
            "Sales",
            "Option A?",
        )
        request = second.request
        assert (request.state, request.answer, request.answered_at) == (
            "replied",
            "Go with B.",
            replied_at,
        )
        assert (request.agent_id, request.agent_name) == (
            world.agent[world.sales].id,
            f"Agent {world.sales}",
        )
        assert request.answered_by is not None
        assert (request.answered_by.kind, request.answered_by.id, request.answered_by.name) == (
            "person",
            world.rita.id,
            "Rita",
        )
        assert request.created_at < replied_at
        assert page.tasks[0].request.answered_at == approved_at
        assert (page.cursor, page.has_more) == (
            encode_cursor(AnsweredKey(replied_at, replied)),
            False,
        )

    def test_since_starts_at_answers_given_at_that_instant_or_later(self, world: World) -> None:
        first, second = world.ask(world.sales), world.ask(world.sales)
        world.answer(first)
        second_at = world.answer(second)

        assert ids(world.read(since=second_at.isoformat())) == [second]

    def test_answers_at_the_same_instant_page_without_a_loop(self, world: World) -> None:
        asked = [world.ask(world.sales) for _ in range(3)]
        with mock.patch("django.utils.timezone.now", return_value=AT):
            for request_id in asked:
                world.answer(request_id)

        first = world.read(limit=2)
        second = world.read(cursor=first.cursor, limit=2)
        third = world.read(cursor=second.cursor, limit=2)

        assert (ids(first), first.has_more) == (asked[:2], True)
        assert (ids(second), second.has_more) == (asked[2:], False)
        assert (ids(third), third.cursor) == ([], second.cursor)

    def test_an_empty_read_from_since_returns_a_cursor_at_since(self, world: World) -> None:
        page = world.read(since=AT.isoformat())

        assert (page.tasks, page.cursor, page.has_more) == (
            (),
            encode_cursor(AnsweredKey(AT, 0)),
            False,
        )

    def test_filters_by_board_and_by_the_agent_that_asked(self, world: World) -> None:
        sales, ops = world.ask(world.sales), world.ask(world.ops)
        world.answer(sales)
        world.answer(ops)

        assert ids(world.read(board_id=world.ops)) == [ops]
        assert ids(world.read(agent_id=world.agent[world.sales].id)) == [sales]

    def test_never_lists_another_workspaces_answers(self, world: World) -> None:
        elsewhere = World()
        elsewhere.answer(elsewhere.ask(elsewhere.sales))

        assert world.read().tasks == ()

    def test_refuses_a_board_or_an_agent_of_another_workspace(self, world: World) -> None:
        theirs = World()

        with pytest.raises(BoardNotFound):
            world.read(board_id=theirs.sales)
        with pytest.raises(WaitingAgentNotFound):
            world.read(agent_id=theirs.agent[theirs.sales].id)

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"since": "nope"}, "Invalid since."),
            ({"cursor": "nope"}, "Invalid cursor."),
            ({"since": AT.isoformat(), "cursor": encode_cursor(AnsweredKey(AT, 1))}, "Give since"),
        ],
    )
    def test_refuses_a_bad_since_or_cursor(
        self, world: World, arguments: dict[str, str], message: str
    ) -> None:
        with pytest.raises(InvalidWaitingQuery, match=message):
            world.read(since=arguments.get("since"), cursor=arguments.get("cursor"))

    @pytest.mark.parametrize("answers", [1, 20])
    def test_reads_in_a_constant_number_of_queries(
        self, world: World, answers: int, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        for _ in range(answers):
            world.answer(world.ask(world.sales))

        # The board, the agent, then every answer with what it shows.
        with django_assert_num_queries(3):
            page = world.read(board_id=world.sales, agent_id=world.agent[world.sales].id)

        assert len(page.tasks) == answers


@pytest.mark.integration
@pytest.mark.django_db
class TestSettlingWindow:
    def test_the_cursor_stops_before_the_first_answer_younger_than_the_window(
        self, world: World, clock: mock.MagicMock
    ) -> None:
        asked = [world.ask(world.sales) for _ in range(3)]
        first_at = world.answer(asked[0])
        for request_id in asked[1:]:
            world.answer(request_id)
        clock.return_value = first_at + SETTLING_WINDOW

        page = world.read()

        assert (ids(page), page.cursor) == (asked, encode_cursor(AnsweredKey(first_at, asked[0])))
        assert ids(world.read(cursor=page.cursor)) == asked[1:]

    def test_the_cursor_stays_while_every_answer_is_fresh(
        self, world: World, clock: mock.MagicMock
    ) -> None:
        asked = world.ask(world.sales)
        clock.return_value = world.answer(asked)

        page = world.read(since=AT.isoformat())

        assert (ids(page), page.cursor) == ([asked], encode_cursor(AnsweredKey(AT, 0)))


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("clock")
def test_within_keeps_only_the_boards_the_caller_reaches(world: World) -> None:
    # K395.2: answers on a board out of reach are not listed.
    sales = world.ask(world.sales)
    world.answer(sales)
    world.answer(world.ask(world.ops))

    page = list_answered.execute(world.workspace_id, within={world.sales})

    assert ids(page) == [sales]


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("clock")
def test_an_answer_names_the_person_asked() -> None:
    directed = directed_request()
    answer_approval.execute(
        Actor.person(directed.person.id), directed.workspace_id, directed.request_id, True, None
    )

    page = list_answered.execute(directed.workspace_id, within=None)

    assert [task.request.to for task in page.tasks] == [directed.person]

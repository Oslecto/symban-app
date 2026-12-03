from datetime import datetime

import pytest
from pytest_django import DjangoAssertNumQueries

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._archive_helpers import archive_board, unarchive_board
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.usecases import create_board, list_columns
from apps.tasks._recipient_helpers import (
    Directed,
    deactivate,
    directed_request,
    join_board,
    leave_board,
    leave_workspace,
)
from apps.tasks.domain.cards import WaitingRequest
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import WaitingAgentNotFound
from apps.tasks.domain.waiting import WaitingTask
from apps.tasks.usecases import (
    answer_approval,
    create_task,
    get_approval_request,
    list_waiting,
    request_approval,
)
from apps.workspaces.domain.entities import Person
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person


class World:
    """A workspace with two boards, each with its agent "SDR" that asks on
    its board's tasks (an agent acts on its own board, K57.4)."""

    def __init__(self) -> None:
        self.workspace_id = WorkspaceFactory.create().id
        self.sales = create_board.execute(self.workspace_id, BoardData(name="Sales"))
        self.ops = create_board.execute(self.workspace_id, BoardData(name="Ops"))
        self.sdr = {
            board.id: AgentFactory.create(board=board, name="SDR")
            for board in (self.sales, self.ops)
        }
        self.board_of: dict[int, int] = {}
        self.key_of: dict[int, str] = {}
        self.asked_at: dict[int, datetime] = {}
        self.events = 0

    def task(self, board_id: int, title: str) -> int:
        column = list_columns.execute(self.workspace_id, board_id)[0]
        task = create_task.execute(
            self.workspace_id, column.id, TaskData(title=title), actor=a_person()
        )
        task_id = task.id
        self.board_of[task_id] = board_id
        self.key_of[task_id] = task.key
        return task_id

    def ask(self, task_id: int, question: str) -> int:
        self.events += 1
        agent = self.sdr[self.board_of[task_id]]
        request = request_approval.execute(
            Actor.agent(agent.id), self.workspace_id, task_id, question, None, f"e{self.events}"
        )
        self.asked_at[request.pk] = request.created_at
        return request.pk

    def entry(
        self, board_id: int, board: str, task_id: int, title: str, request_id: int, question: str
    ) -> WaitingTask:
        request = WaitingRequest(request_id, question, "Approve", self.sdr[board_id].id, "SDR")
        key = self.key_of[task_id]
        return WaitingTask(board_id, board, task_id, key, title, request, self.asked_at[request_id])


@pytest.fixture
def world(db: None) -> World:
    return World()


@pytest.mark.integration
@pytest.mark.django_db
class TestListWaiting:
    def test_lists_every_waiting_task_of_the_workspace_oldest_first(self, world: World) -> None:
        email, case = world.task(world.sales.id, "Email"), world.task(world.ops.id, "Case")
        world.task(world.sales.id, "Quiet")
        first = world.ask(case, "Publish?")
        second = world.ask(email, "Send?")
        elsewhere = World()
        elsewhere.ask(elsewhere.task(elsewhere.sales.id, "Theirs"), "Not yours?")

        waiting = list_waiting.execute(world.workspace_id, within=None)

        assert waiting.tasks == (
            world.entry(world.ops.id, "Ops", case, "Case", first, "Publish?"),
            world.entry(world.sales.id, "Sales", email, "Email", second, "Send?"),
        )
        assert waiting.count == 2

    def test_a_supersede_keeps_the_count_and_shows_the_new_question(self, world: World) -> None:
        email = world.task(world.sales.id, "Email")
        world.ask(email, "Old?")
        new = world.ask(email, "New?")

        waiting = list_waiting.execute(world.workspace_id, within=None)

        assert waiting.tasks == (world.entry(world.sales.id, "Sales", email, "Email", new, "New?"),)

    def test_an_answered_task_is_no_longer_waiting(self, world: World) -> None:
        email = world.task(world.sales.id, "Email")
        request_id = world.ask(email, "Send?")
        ana = Actor.person(MembershipFactory.create(workspace_id=world.workspace_id).user_id)

        answer_approval.execute(ana, world.workspace_id, request_id, True, None)

        assert list_waiting.execute(world.workspace_id, within=None).count == 0

    def test_filters_by_board(self, world: World) -> None:
        email, case = world.task(world.sales.id, "Email"), world.task(world.ops.id, "Case")
        world.ask(email, "Send?")
        publish = world.ask(case, "Publish?")

        waiting = list_waiting.execute(world.workspace_id, world.ops.id, within=None)

        assert waiting.tasks == (
            world.entry(world.ops.id, "Ops", case, "Case", publish, "Publish?"),
        )

    def test_filters_by_the_agent_that_asked(self, world: World) -> None:
        email, case = world.task(world.sales.id, "Email"), world.task(world.ops.id, "Case")
        world.ask(email, "Send?")
        publish = world.ask(case, "Publish?")

        waiting = list_waiting.execute(
            world.workspace_id, agent_id=world.sdr[world.ops.id].id, within=None
        )

        assert waiting.tasks == (
            world.entry(world.ops.id, "Ops", case, "Case", publish, "Publish?"),
        )

    def test_an_agent_of_another_workspace_is_refused(self, world: World) -> None:
        theirs = AgentFactory.create()

        with pytest.raises(
            WaitingAgentNotFound,
            match=rf"^agent_id {theirs.id} is not an agent of your workspace \(list_agents\)\.$",
        ):
            list_waiting.execute(world.workspace_id, agent_id=theirs.id, within=None)

    def test_hides_a_board_of_another_workspace(self, world: World) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))

        with pytest.raises(BoardNotFound):
            list_waiting.execute(world.workspace_id, theirs.id, within=None)

    def test_reads_in_one_query(
        self, world: World, django_assert_max_num_queries: DjangoAssertNumQueries
    ) -> None:
        for n in range(4):
            world.ask(world.task(world.sales.id, f"T{n}"), "Go?")

        with django_assert_max_num_queries(1):
            list_waiting.execute(world.workspace_id, within=None)

    def test_an_archived_boards_requests_wait_on_nobody_until_it_is_back(
        self, world: World
    ) -> None:
        # K157.4: a filter, not a change of state. The request stays open and
        # is listed again once the board is unarchived.
        email, case = world.task(world.sales.id, "Email"), world.task(world.ops.id, "Case")
        send = world.ask(email, "Send?")
        publish = world.ask(case, "Publish?")
        archive_board(world.ops.id)

        archived = list_waiting.execute(world.workspace_id, within=None)
        on_the_board = list_waiting.execute(world.workspace_id, world.ops.id, within=None)
        state = get_approval_request.execute(world.workspace_id, publish).state
        unarchive_board(world.ops.id)

        sales_entry = world.entry(world.sales.id, "Sales", email, "Email", send, "Send?")
        assert archived.tasks == (sales_entry,)
        assert on_the_board.tasks == ()
        assert state == "open"
        assert list_waiting.execute(world.workspace_id, within=None).tasks == (
            sales_entry,
            world.entry(world.ops.id, "Ops", case, "Case", publish, "Publish?"),
        )


@pytest.mark.integration
@pytest.mark.django_db
def test_within_keeps_only_the_boards_the_caller_reaches(world: World) -> None:
    # K395.2: a request on a board out of reach is not listed, nor counted.
    email, case = world.task(world.sales.id, "Email"), world.task(world.ops.id, "Case")
    world.ask(case, "Publish?")
    second = world.ask(email, "Send?")

    waiting = list_waiting.execute(world.workspace_id, within={world.sales.id})

    assert waiting.tasks == (world.entry(world.sales.id, "Sales", email, "Email", second, "Send?"),)
    assert waiting.count == 1


@pytest.mark.integration
@pytest.mark.django_db
class TestListWaitingRecipient:
    """K413 (D4): `to` is the person asked while they can still answer."""

    def _to(self, directed: Directed) -> Person | None:
        (entry,) = list_waiting.execute(directed.workspace_id, within=None).tasks
        return entry.request.to

    def test_a_request_for_anyone_has_no_recipient(self, world: World) -> None:
        world.ask(world.task(world.sales.id, "Email"), "Send?")

        (entry,) = list_waiting.execute(world.workspace_id, within=None).tasks

        assert entry.request.to is None

    def test_names_the_person_asked(self) -> None:
        directed = directed_request()

        assert self._to(directed) == directed.person

    def test_a_deactivated_person_reads_as_anyone(self) -> None:
        directed = directed_request()

        deactivate(directed)

        assert self._to(directed) is None

    def test_a_person_who_left_the_workspace_is_never_shown(self) -> None:
        directed = directed_request()

        leave_workspace(directed)

        assert self._to(directed) is None

    def test_a_person_who_can_no_longer_answer_is_named_for_the_notice(self) -> None:
        directed = directed_request(private=True)
        (entry,) = list_waiting.execute(directed.workspace_id, within=None).tasks
        assert entry.request.lost_to == ""

        leave_board(directed)

        (entry,) = list_waiting.execute(directed.workspace_id, within=None).tasks
        assert (entry.request.to, entry.request.lost_to) == (None, "Ana Souza")

    def test_a_person_taken_off_a_private_board_reads_as_anyone_until_back(self) -> None:
        directed = directed_request(private=True)
        leave_board(directed)
        assert self._to(directed) is None

        join_board(directed)

        assert self._to(directed) == directed.person

    def test_reads_each_recipient_once(
        self, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        directed = directed_request()
        list_waiting.execute(directed.workspace_id, within=None)

        # The requests, then the recipient's membership, role and boards.
        with django_assert_num_queries(4):
            list_waiting.execute(directed.workspace_id, within=None)

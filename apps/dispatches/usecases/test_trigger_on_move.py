"""The trigger-column trigger (#27), through the move_task use case the
board's drag and drop and the MCP tool share."""

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.usecases import archive_agent
from apps.boards.factories import ColumnFactory
from apps.boards.usecases import set_column_trigger
from apps.dispatches._dispatch_helpers import agent_with_webhook, sent_activity
from apps.dispatches.usecases import list_deliveries
from apps.tasks.domain.timeline import entry_json
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import assign_task, list_activity, move_task
from apps.workspaces.factories import MembershipFactory

EVENT = "task.entered_trigger_column"


class Board:
    """A task in To do with two agents and a person assigned, and an empty
    trigger column "Ready" on the same board."""

    def __init__(self) -> None:
        self.task = TaskFactory.create(position=0)
        board = self.task.column.board
        self.workspace_id = board.workspace_id
        self.ready = ColumnFactory.create(board=board, name="Ready")
        self.plain = ColumnFactory.create(board=board, name="Plain")
        set_column_trigger.execute(self.workspace_id, self.ready.id, is_trigger=True)
        self.coder, self.reviewer = agent_with_webhook(self.task), agent_with_webhook(self.task)
        self.person = Actor.person(MembershipFactory.create(workspace_id=self.workspace_id).user_id)
        for assignee in (Actor.agent(self.coder.id), Actor.agent(self.reviewer.id), self.person):
            assign_task.execute(self.workspace_id, self.task.id, assignee, actor=assignee)

    def move(self, column_id: int, actor: Actor, position: int | None = None) -> None:
        move_task.execute(self.workspace_id, self.task.id, column_id, position, actor=actor)

    def events(self, agent_id: int) -> list[str]:
        return [d.event for d in list_deliveries.execute(agent_id)]


@pytest.fixture
def board(db: None) -> Board:
    return Board()


@pytest.mark.integration
@pytest.mark.django_db
class TestTriggerOnMove:
    def test_entering_a_trigger_column_dispatches_once_to_each_assigned_agent(
        self, board: Board
    ) -> None:
        board.move(board.ready.id, board.person)

        assert board.events(board.coder.id) == [EVENT]
        assert board.events(board.reviewer.id) == [EVENT]
        (delivery,) = list_deliveries.execute(board.coder.id)
        assert delivery.task_id == board.task.id

    def test_an_archived_agent_still_on_a_done_task_is_not_woken(self, board: Board) -> None:
        # K109: a done task keeps its archived agent as a record; moving it
        # back into a trigger column wakes only the active ones.
        board.move(board.plain.id, board.person)  # the last column: done
        archive_agent.execute(board.workspace_id, board.coder.id, actor=board.person)

        board.move(board.ready.id, board.person)

        assert board.events(board.coder.id) == []
        assert board.events(board.reviewer.id) == [EVENT]

    def test_an_agent_moving_the_task_triggers_only_the_others(self, board: Board) -> None:
        board.move(board.ready.id, Actor.agent(board.coder.id))

        assert (board.events(board.coder.id), board.events(board.reviewer.id)) == ([], [EVENT])

    def test_idempotent_replaying_the_move_does_not_dispatch_again(self, board: Board) -> None:
        board.move(board.ready.id, board.person, 0)
        board.move(board.ready.id, board.person, 0)

        assert board.events(board.coder.id) == [EVENT]

    def test_reordering_inside_the_trigger_column_does_not_dispatch(self, board: Board) -> None:
        board.move(board.ready.id, board.person)
        TaskFactory.create(column=board.ready, position=1)

        board.move(board.ready.id, board.person, 1)

        assert board.events(board.coder.id) == [EVENT]

    def test_entering_a_plain_column_dispatches_nothing(self, board: Board) -> None:
        board.move(board.plain.id, board.person)

        assert board.events(board.coder.id) == []

    def test_leaving_and_entering_again_dispatches_again(self, board: Board) -> None:
        board.move(board.ready.id, board.person)
        board.move(board.plain.id, board.person)
        board.move(board.ready.id, board.person)

        assert board.events(board.coder.id) == [EVENT, EVENT]

    def test_the_payload_carries_the_moved_entry(self, board: Board) -> None:
        board.move(board.ready.id, board.person)

        moved = list_activity.execute(board.workspace_id, board.task.id)[-1]
        assert entry_json(moved)["kind"] == "moved"
        assert sent_activity(board.coder.id) == [entry_json(moved)]

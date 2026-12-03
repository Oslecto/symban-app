"""K174: transition_task passes a card in one call, composing add_comment,
move_task, assign_task and set_agent_status in one transaction."""

from typing import Any

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentArchived, EventIdUsedByAnotherAction
from apps.agents.factories import AgentFactory
from apps.agents.usecases import archive_agent
from apps.boards.domain.column_names import ColumnName
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.boards.usecases import set_column_trigger
from apps.dispatches._dispatch_helpers import agent_with_webhook
from apps.dispatches.usecases import list_deliveries
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks.domain.exceptions import (
    AgentNotAssigned,
    AssigneeOnAnotherBoard,
    InvalidComment,
    TaskNotFound,
)
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import assign_task, get_task, move_tasks, transition_task
from apps.workspaces.factories import MembershipFactory, a_person


class Board:
    """A task in To do, assigned to the Dev agent (who calls), and the
    Review agent of the same board, not yet assigned. Both have webhooks."""

    def __init__(self) -> None:
        self.task = TaskFactory.create(position=0)
        board = self.task.column.board
        self.workspace_id = board.workspace_id
        self.todo = self.task.column
        self.doing = ColumnFactory.create(board=board, name="Em revisão", position=1)
        self.dev = agent_with_webhook(self.task)
        self.review = agent_with_webhook(self.task)
        self.actor = Actor.agent(self.dev.id)
        assign_task.execute(self.workspace_id, self.task.id, self.actor, actor=a_person())

    def transition(self, event_id: str = "t1", **kwargs: Any) -> transition_task.Transition:
        arguments: dict[str, Any] = {"column": self.doing.id, "comment": "PR opened"}
        arguments.update(kwargs)
        return transition_task.execute(
            self.workspace_id,
            self.task.id,
            actor=self.actor,
            event=agent_event(self.dev.id, event_id),
            **arguments,
        )

    def kinds(self) -> list[str]:
        return [kind for kind, *_ in timeline(self.task.id)]

    def column_id(self) -> int:
        return get_task.execute(self.workspace_id, self.task.id).column_id

    def events(self, agent_id: int) -> list[str]:
        return [d.event for d in list_deliveries.execute(agent_id)]

    def assignees(self) -> list[Actor]:
        return [a.actor for a in get_task.execute(self.workspace_id, self.task.id).assignees]

    def status(self, agent_id: int) -> str:
        task = get_task.execute(self.workspace_id, self.task.id)
        (agent,) = [a for a in task.assignees if a.actor == Actor.agent(agent_id)]
        return agent.status.value


@pytest.fixture
def board(db: None) -> Board:
    return Board()


@pytest.mark.integration
@pytest.mark.django_db
class TestTransitionTask:
    def test_comments_moves_assigns_and_sets_status_in_that_order(self, board: Board) -> None:
        before = len(board.kinds())

        result = board.transition(
            position=0, assign_agent_id=board.review.id, status=AgentStatus.STOPPED, replace=False
        )

        new = timeline(board.task.id)[before:]
        assert [(kind, actor) for kind, actor, *_ in new] == [
            ("comment", board.actor),
            ("moved", board.actor),
            ("assigned", board.actor),
            ("status_changed", board.actor),
        ]
        assert new[0][2] == "PR opened"
        assert (result.task.id, result.task.column.id, result.task.position) == (
            board.task.id,
            board.doing.id,
            0,
        )
        assert result.task.column.name == "Em revisão"
        assert (result.comment.kind, result.comment.text) == ("comment", "PR opened")
        assert board.column_id() == board.doing.id
        assert board.status(board.review.id) == "none"
        assert board.status(board.dev.id) == "stopped"

    def test_without_the_optional_steps_only_comments_and_moves(self, board: Board) -> None:
        before = len(board.kinds())

        board.transition()

        assert board.kinds()[before:] == ["comment", "moved"]
        assert board.status(board.dev.id) == "none"

    def test_to_the_current_column_records_no_move(self, board: Board) -> None:
        before = len(board.kinds())

        board.transition(column=board.todo.id, status=AgentStatus.WORKING)

        assert board.kinds()[before:] == ["comment", "status_changed"]
        assert board.column_id() == board.todo.id

    def test_takes_the_column_by_name(self, board: Board) -> None:
        board.transition(column=ColumnName("em revisao"))

        assert board.column_id() == board.doing.id

    def test_assigning_yourself_lets_you_set_your_status(self, board: Board) -> None:
        other = AgentFactory.create(workspace_id=board.workspace_id)
        before = len(board.kinds())

        board.transition(assign_agent_id=board.review.id)  # review now on it
        result = transition_task.execute(
            board.workspace_id,
            board.task.id,
            board.todo.id,
            "Taking it",
            actor=Actor.agent(other.id),
            event=agent_event(other.id, "t1"),
            assign_agent_id=other.id,
            status=AgentStatus.WORKING,
            replace=False,
        )

        assert board.kinds()[before:][-4:] == ["comment", "moved", "assigned", "status_changed"]
        assert result.task.column.id == board.todo.id
        assert board.status(other.id) == "working"

    def test_replay_transition_task(self, board: Board) -> None:
        first = board.transition(assign_agent_id=board.review.id, status=AgentStatus.STOPPED)
        kinds, entries = board.kinds(), activity_count()
        second = board.transition(assign_agent_id=board.review.id, status=AgentStatus.STOPPED)

        assert (board.kinds(), activity_count()) == (kinds, entries)
        assert second.comment == first.comment
        assert (second.task.id, second.task.column.id) == (first.task.id, first.task.column.id)
        assert board.events(board.review.id) == ["task.assigned"]

    def test_replay_of_an_event_id_spent_on_another_action_is_refused(self, board: Board) -> None:
        # K431: the id was first spent on move_tasks, whose stored result
        # has no activity_id; the replay raised KeyError (an HTTP 500).
        move_tasks.execute(
            board.workspace_id,
            [board.task.id],
            board.todo.id,
            None,
            None,
            actor=board.actor,
            event=agent_event(board.dev.id, "t1"),
        )
        kinds, entries = board.kinds(), activity_count()

        with pytest.raises(EventIdUsedByAnotherAction, match=r"\(move_tasks\)"):
            board.transition(assign_agent_id=board.review.id, status=AgentStatus.STOPPED)

        assert (board.kinds(), activity_count()) == (kinds, entries)
        assert board.column_id() == board.todo.id
        assert board.assignees() == [board.actor]

    def test_replay_after_the_task_moved_on_still_answers_the_first_comment(
        self, board: Board
    ) -> None:
        first = board.transition()
        board.transition(event_id="t2", column=board.todo.id)

        replay = board.transition()

        assert replay.comment == first.comment
        assert board.column_id() == board.todo.id

    def test_a_replay_naming_a_task_of_another_workspace_is_not_found(self, board: Board) -> None:
        board.transition()

        with pytest.raises(TaskNotFound):
            transition_task.execute(
                board.workspace_id,
                TaskFactory.create().id,
                board.doing.id,
                "PR opened",
                actor=board.actor,
                event=agent_event(board.dev.id, "t1"),
            )


@pytest.mark.integration
@pytest.mark.django_db
class TestTransitionTaskReplace:
    """K220: passing the card on hands it over. By default the assigned
    agent replaces the task's other agents; people stay."""

    def test_the_assigned_agent_replaces_the_others_by_default(self, board: Board) -> None:
        ana = Actor.person(MembershipFactory.create(workspace_id=board.workspace_id).user_id)
        assign_task.execute(board.workspace_id, board.task.id, ana, actor=ana)
        before = len(board.kinds())

        board.transition(assign_agent_id=board.review.id, status=AgentStatus.STOPPED)

        # The caller left the card, so its status went with it: no error.
        assert board.kinds()[before:] == ["comment", "moved", "assigned", "unassigned"]
        assert board.assignees() == [ana, Actor.agent(board.review.id)]
        assert board.events(board.dev.id) == ["task.assigned"]

    def test_replace_false_only_adds(self, board: Board) -> None:
        board.transition(assign_agent_id=board.review.id, replace=False)

        assert board.assignees() == [board.actor, Actor.agent(board.review.id)]

    def test_without_an_agent_to_assign_nobody_leaves(self, board: Board) -> None:
        board.transition(replace=True, status=AgentStatus.STOPPED)

        assert board.assignees() == [board.actor]
        assert board.status(board.dev.id) == "stopped"

    def test_assigning_yourself_drops_the_others_and_keeps_your_status(self, board: Board) -> None:
        board.transition(assign_agent_id=board.review.id, replace=False)
        review = Actor.agent(board.review.id)

        transition_task.execute(
            board.workspace_id,
            board.task.id,
            board.todo.id,
            "Taking it",
            actor=review,
            event=agent_event(board.review.id, "t1"),
            assign_agent_id=board.review.id,
            status=AgentStatus.WORKING,
        )

        assert board.assignees() == [review]
        assert board.status(board.review.id) == "working"

    def test_replay_replace_assigns_and_removes_once(self, board: Board) -> None:
        board.transition(assign_agent_id=board.review.id)
        kinds, entries = board.kinds(), activity_count()

        board.transition(assign_agent_id=board.review.id)

        assert (board.kinds(), activity_count()) == (kinds, entries)
        assert board.kinds().count("unassigned") == 1
        assert board.assignees() == [Actor.agent(board.review.id)]
        assert board.events(board.review.id) == ["task.assigned"]


@pytest.mark.integration
@pytest.mark.django_db
class TestTransitionTaskIsAllOrNothing:
    def _assert_untouched(self, board: Board, kinds: list[str]) -> None:
        assert board.kinds() == kinds
        assert board.column_id() == board.todo.id
        assert board.events(board.review.id) == []
        assert board.status(board.dev.id) == "none"

    def test_an_agent_of_another_board_changes_nothing(self, board: Board) -> None:
        other_board = BoardFactory.create(workspace_id=board.workspace_id)
        stranger = AgentFactory.create(board=other_board)
        kinds = board.kinds()

        with pytest.raises(AssigneeOnAnotherBoard):
            board.transition(assign_agent_id=stranger.id, status=AgentStatus.STOPPED)

        self._assert_untouched(board, kinds)

    def test_the_failed_event_id_is_released_for_a_retry(self, board: Board) -> None:
        archived = AgentFactory.create(workspace_id=board.workspace_id)
        archive_agent.execute(board.workspace_id, archived.id, actor=a_person())
        with pytest.raises(AgentArchived):
            board.transition(assign_agent_id=archived.id)
        kinds = board.kinds()

        board.transition(assign_agent_id=board.review.id, replace=False)

        assert board.kinds()[len(kinds) :] == ["comment", "moved", "assigned"]
        assert board.events(board.review.id) == ["task.assigned"]

    def test_a_status_without_being_assigned_changes_nothing(self, board: Board) -> None:
        outsider = AgentFactory.create(workspace_id=board.workspace_id)
        kinds = board.kinds()

        with pytest.raises(AgentNotAssigned):
            transition_task.execute(
                board.workspace_id,
                board.task.id,
                board.doing.id,
                "PR opened",
                actor=Actor.agent(outsider.id),
                event=agent_event(outsider.id, "t1"),
                assign_agent_id=board.review.id,
                status=AgentStatus.STOPPED,
            )

        self._assert_untouched(board, kinds)

    def test_a_blank_comment_changes_nothing(self, board: Board) -> None:
        kinds = board.kinds()

        with pytest.raises(InvalidComment):
            board.transition(comment="   ")

        self._assert_untouched(board, kinds)

    def test_a_task_of_another_workspace_is_not_found(self, board: Board) -> None:
        elsewhere = TaskFactory.create()

        with pytest.raises(TaskNotFound):
            transition_task.execute(
                board.workspace_id,
                elsewhere.id,
                board.doing.id,
                "PR opened",
                actor=board.actor,
                event=agent_event(board.dev.id, "t1"),
            )


@pytest.mark.integration
@pytest.mark.django_db
class TestTransitionTaskIntoATriggerColumn:
    def test_the_new_assignee_hears_task_assigned_and_the_others_the_trigger(
        self, board: Board
    ) -> None:
        coder = agent_with_webhook(board.task)
        assign_task.execute(
            board.workspace_id, board.task.id, Actor.agent(coder.id), actor=a_person()
        )
        set_column_trigger.execute(board.workspace_id, board.doing.id, is_trigger=True)

        board.transition(assign_agent_id=board.review.id)

        assert sorted(board.events(coder.id)) == ["task.assigned", "task.entered_trigger_column"]
        assert board.events(board.review.id) == ["task.assigned"]
        # The caller hears nothing: only its own assignment, before.
        assert board.events(board.dev.id) == ["task.assigned"]

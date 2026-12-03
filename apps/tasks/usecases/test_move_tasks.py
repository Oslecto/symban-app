from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.column_names import ColumnName
from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.factories import ColumnFactory
from apps.boards.usecases import set_column_trigger
from apps.dispatches._dispatch_helpers import TEST_SECRET
from apps.dispatches.usecases import list_deliveries
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks._batch_helpers import Batch, a_batch
from apps.tasks.domain.exceptions import (
    InvalidTaskBatch,
    TasksArchived,
    TasksNotFound,
    TasksOnSeveralBoards,
)
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import (
    add_comment,
    archive_task,
    assign_task,
    list_tasks,
    move_task,
    move_tasks,
)

if TYPE_CHECKING:
    from apps.agents.models import Agent


def _column(batch: Batch, column_id: int) -> list[str]:
    return [t.title for t in list_tasks.execute(batch.workspace_id, batch.board_id, column_id)]


def _reviewer(batch: Batch) -> "Agent":
    """An agent of the batch's board with a webhook, to be woken."""
    return AgentFactory.create(
        board_id=batch.board_id,
        webhook_url="https://agent.example/hook",
        webhook_secret=TEST_SECRET,
    )


def _move(
    batch: Batch,
    task_ids: list[int],
    column: int | ColumnName,
    position: int | None = None,
    comment: str | None = None,
    event_id: str = "batch-1",
) -> move_tasks.BatchAnswer:
    return move_tasks.execute(
        batch.workspace_id,
        task_ids,
        column,
        position,
        comment,
        actor=batch.agent,
        event=batch.event(event_id),
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestMoveTasks:
    def test_moves_to_the_bottom_in_the_order_given(self) -> None:
        batch = a_batch("A", "B", "C", "X")
        move_task.execute(batch.workspace_id, batch.tasks["X"], batch.doing, actor=batch.agent)

        tasks, result = _move(batch, batch.ids("C", "A"), batch.doing)

        assert _column(batch, batch.doing) == ["X", "C", "A"]
        assert _column(batch, batch.todo) == ["B"]
        assert [task.pk for task in tasks] == batch.ids("C", "A")
        assert [task.column.name for task in tasks] == ["Doing", "Doing"]
        assert result.comment_ids == ()

    def test_enters_from_the_position_given_in_the_order_given(self) -> None:
        batch = a_batch("A", "B", "X", "Y")
        for title in ("X", "Y"):
            move_task.execute(batch.workspace_id, batch.tasks[title], batch.done, actor=batch.agent)

        _move(batch, batch.ids("B", "A"), batch.done, position=1)

        assert _column(batch, batch.done) == ["X", "B", "A", "Y"]

    def test_takes_tasks_from_several_columns_and_a_column_by_name(self) -> None:
        batch = a_batch("A", "B")
        move_task.execute(batch.workspace_id, batch.tasks["B"], batch.doing, actor=batch.agent)

        _move(batch, batch.ids("A", "B"), ColumnName("done"))

        assert _column(batch, batch.done) == ["A", "B"]

    def test_each_timeline_is_the_one_of_the_single_calls(self) -> None:
        batch = a_batch("A", "B", "Single")
        single = batch.tasks["Single"]
        add_comment.execute(batch.workspace_id, single, "To review.", actor=batch.agent)
        move_task.execute(batch.workspace_id, single, batch.doing, actor=batch.agent)

        _, result = _move(batch, batch.ids("A", "B"), batch.doing, comment="To review.")

        expected = timeline(single)[1:]
        assert [entry[0] for entry in expected] == ["comment", "moved"]
        for task_id in batch.ids("A", "B"):
            assert timeline(task_id)[1:] == expected
        assert [task_id for task_id, _ in result.comment_ids] == batch.ids("A", "B")

    def test_entering_a_trigger_column_wakes_the_agents_of_each_task(self) -> None:
        batch = a_batch("A", "B")
        set_column_trigger.execute(batch.workspace_id, batch.doing, is_trigger=True)
        reviewer = _reviewer(batch)
        for task_id in batch.ids("A", "B"):
            assign_task.execute(
                batch.workspace_id, task_id, Actor.agent(reviewer.id), actor=batch.agent
            )

        _move(batch, batch.ids("A", "B"), batch.doing)

        woken = [
            d.task_id
            for d in list_deliveries.execute(reviewer.id)
            if d.event == "task.entered_trigger_column"
        ]
        assert sorted(woken, key=str) == sorted(batch.ids("A", "B"), key=str)

    def test_archived_tasks_refuse_the_whole_batch_naming_them_all(self) -> None:
        batch = a_batch("A", "B", "C")
        for title in ("A", "C"):
            archive_task.execute(batch.workspace_id, batch.tasks[title], actor=batch.agent)
        before = activity_count()
        a, c = batch.ids("A", "C")

        with pytest.raises(TasksArchived, match=rf"^Archived tasks: {a}, {c}\. Restore"):
            _move(batch, batch.ids("A", "B", "C"), batch.doing, comment="Go")

        assert activity_count() == before
        assert _column(batch, batch.todo) == ["B"]

    def test_a_task_of_another_workspace_refuses_the_whole_batch(self) -> None:
        batch = a_batch("A")
        theirs = TaskFactory.create().pk
        before = activity_count()

        with pytest.raises(TasksNotFound, match=rf"^Tasks not found: {theirs}\.$"):
            _move(batch, [batch.tasks["A"], theirs], batch.doing, comment="Go")

        assert activity_count() == before
        assert _column(batch, batch.todo) == ["A"]

    def test_tasks_of_several_boards_refuse_the_whole_batch(self) -> None:
        batch = a_batch("A")
        elsewhere = TaskFactory.create(column__board__workspace_id=batch.workspace_id)

        with pytest.raises(TasksOnSeveralBoards):
            _move(batch, [batch.tasks["A"], elsewhere.pk], batch.doing)

        assert _column(batch, batch.todo) == ["A"]

    def test_a_column_of_another_board_refuses_the_whole_batch(self) -> None:
        batch = a_batch("A", "B")
        before = activity_count()

        with pytest.raises(ColumnNotFound):
            _move(batch, batch.ids("A", "B"), ColumnFactory.create().pk, comment="Go")

        assert activity_count() == before
        assert _column(batch, batch.todo) == ["A", "B"]

    def test_refuses_a_bad_list_of_ids(self) -> None:
        batch = a_batch("A")

        with pytest.raises(InvalidTaskBatch):
            _move(batch, [batch.tasks["A"]] * 2, batch.doing)


@pytest.mark.integration
@pytest.mark.django_db
class TestReplay:
    def test_replay_move_tasks(self) -> None:
        batch = a_batch("A", "B")
        set_column_trigger.execute(batch.workspace_id, batch.doing, is_trigger=True)
        reviewer = _reviewer(batch)
        for task_id in batch.ids("A", "B"):
            assign_task.execute(
                batch.workspace_id, task_id, Actor.agent(reviewer.id), actor=batch.agent
            )

        first = _move(batch, batch.ids("A", "B"), batch.doing, comment="Go")
        entries = activity_count()
        deliveries = len(list_deliveries.execute(reviewer.id))
        second = _move(batch, batch.ids("A", "B"), batch.doing, comment="Go")

        assert second == first
        assert activity_count() == entries
        assert len(list_deliveries.execute(reviewer.id)) == deliveries
        for task_id in batch.ids("A", "B"):
            assert [entry[0] for entry in timeline(task_id)].count("comment") == 1

    def test_a_replay_answers_with_the_tasks_as_they_are_now(self) -> None:
        batch = a_batch("A")
        _move(batch, batch.ids("A"), batch.doing)
        move_task.execute(batch.workspace_id, batch.tasks["A"], batch.done, actor=batch.agent)

        tasks, _ = _move(batch, batch.ids("A"), batch.doing)

        assert tasks[0].column_id == batch.done

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import ActingAgentOnAnotherBoard
from apps.agents.factories import AgentFactory
from apps.dispatches.factories import WorkspaceWebhookFactory
from apps.dispatches.models import WebhookDelivery
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks._batch_helpers import a_batch
from apps.tasks._subtask_helpers import a_family
from apps.tasks.domain.exceptions import (
    InvalidComment,
    InvalidTaskBatch,
    TasksNotFound,
    TasksOnSeveralBoards,
)
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import add_comment, archive_task, archive_tasks, get_task, unarchive_task


def _archived(workspace_id: int, task_ids: list[int]) -> list[bool]:
    return [get_task.execute(workspace_id, task_id).archived for task_id in task_ids]


@pytest.mark.integration
@pytest.mark.django_db
class TestArchiveTasks:
    def test_archives_each_task_and_answers_in_the_order_given(self) -> None:
        batch = a_batch("A", "B", "C")

        tasks, result = archive_tasks.execute(
            batch.workspace_id, batch.ids("C", "A"), None, actor=batch.agent, event=batch.event()
        )

        assert [task.pk for task in tasks] == batch.ids("C", "A")
        assert [task.archived_at is not None for task in tasks] == [True, True]
        assert _archived(batch.workspace_id, batch.ids("A", "B", "C")) == [True, False, True]
        assert (result.comment_ids, result.cascaded_task_ids) == ((), ())

    def test_each_timeline_is_the_one_of_the_single_calls(self) -> None:
        batch = a_batch("A", "B", "C", "Single")
        single = batch.tasks["Single"]
        add_comment.execute(batch.workspace_id, single, "Done, archiving.", actor=batch.agent)
        archive_task.execute(batch.workspace_id, single, actor=batch.agent)

        archive_tasks.execute(
            batch.workspace_id,
            batch.ids("A", "B", "C"),
            "Done, archiving.",
            actor=batch.agent,
            event=batch.event(),
        )

        # The first entry is "created", by the person who created each task.
        expected = timeline(single)[1:]
        assert [entry[0] for entry in expected] == ["comment", "archived"]
        for task_id in batch.ids("A", "B", "C"):
            assert timeline(task_id)[1:] == expected

    def test_answers_the_comment_posted_on_each_task(self) -> None:
        batch = a_batch("A", "B")

        _, result = archive_tasks.execute(
            batch.workspace_id, batch.ids("A", "B"), "Bye", actor=batch.agent, event=batch.event()
        )

        comments = [
            [entry for entry in timeline(task_id) if entry[0] == "comment"]
            for task_id in batch.ids("A", "B")
        ]
        assert [len(c) for c in comments] == [1, 1]
        assert [task_id for task_id, _ in result.comment_ids] == batch.ids("A", "B")
        assert result.comment_id(batch.tasks["A"]) != result.comment_id(batch.tasks["B"])

    def test_a_parent_takes_its_subtasks_along(self) -> None:
        family = a_family()
        sub = family.subtask("K54.1", family.doing)
        agent = Actor.agent(AgentFactory.create(board_id=family.board_id).id)

        _, result = archive_tasks.execute(
            family.workspace_id,
            [family.parent.pk],
            None,
            actor=agent,
            event=agent_event(agent.id, "batch-1"),
        )

        assert result.cascaded_task_ids == (sub.pk,)
        assert _archived(family.workspace_id, [sub.pk]) == [True]

    def test_an_archived_task_stays_as_it_is_but_gets_the_comment(self) -> None:
        batch = a_batch("A")
        archive_task.execute(batch.workspace_id, batch.tasks["A"], actor=batch.agent)

        archive_tasks.execute(
            batch.workspace_id, batch.ids("A"), "Again", actor=batch.agent, event=batch.event()
        )

        assert [entry[0] for entry in timeline(batch.tasks["A"])] == [
            "created",
            "archived",
            "comment",
        ]

    def test_a_task_of_another_workspace_refuses_the_whole_batch(self) -> None:
        batch = a_batch("A", "B")
        theirs = TaskFactory.create().pk
        before = activity_count()

        with pytest.raises(TasksNotFound, match=rf"^Tasks not found: {theirs}, 999999\.$"):
            archive_tasks.execute(
                batch.workspace_id,
                [batch.tasks["A"], theirs, 999_999, batch.tasks["B"]],
                "Bye",
                actor=batch.agent,
                event=batch.event(),
            )

        assert activity_count() == before
        assert _archived(batch.workspace_id, batch.ids("A", "B")) == [False, False]

    def test_tasks_of_several_boards_refuse_the_whole_batch(self) -> None:
        batch = a_batch("A")
        elsewhere = TaskFactory.create(column__board__workspace_id=batch.workspace_id)
        before = activity_count()

        with pytest.raises(TasksOnSeveralBoards):
            archive_tasks.execute(
                batch.workspace_id,
                [batch.tasks["A"], elsewhere.pk],
                "Bye",
                actor=batch.agent,
                event=batch.event(),
            )

        assert activity_count() == before
        assert _archived(batch.workspace_id, batch.ids("A")) == [False]

    def test_an_agent_of_another_board_refuses_the_whole_batch(self) -> None:
        batch = a_batch("A")
        other = TaskFactory.create(column__board__workspace_id=batch.workspace_id)
        before = activity_count()

        with pytest.raises(ActingAgentOnAnotherBoard):
            archive_tasks.execute(
                batch.workspace_id, [other.pk], "Bye", actor=batch.agent, event=batch.event()
            )

        assert activity_count() == before
        assert _archived(batch.workspace_id, [other.pk]) == [False]

    def test_a_refused_batch_leaves_its_event_id_free(self) -> None:
        batch = a_batch("A")
        with pytest.raises(TasksNotFound):
            archive_tasks.execute(
                batch.workspace_id, [999_999], None, actor=batch.agent, event=batch.event()
            )

        archive_tasks.execute(
            batch.workspace_id, batch.ids("A"), None, actor=batch.agent, event=batch.event()
        )

        assert _archived(batch.workspace_id, batch.ids("A")) == [True]

    @pytest.mark.parametrize("task_ids", [[], list(range(1, 52)), [1, 1]])
    def test_refuses_a_bad_list_of_ids(self, task_ids: list[int]) -> None:
        batch = a_batch()

        with pytest.raises(InvalidTaskBatch):
            archive_tasks.execute(
                batch.workspace_id, task_ids, None, actor=batch.agent, event=batch.event()
            )

    def test_refuses_a_blank_comment_and_changes_nothing(self) -> None:
        batch = a_batch("A")

        with pytest.raises(InvalidComment):
            archive_tasks.execute(
                batch.workspace_id, batch.ids("A"), "  ", actor=batch.agent, event=batch.event()
            )

        assert _archived(batch.workspace_id, batch.ids("A")) == [False]


@pytest.mark.integration
@pytest.mark.django_db
class TestReplay:
    def test_replay_archive_tasks(self) -> None:
        batch = a_batch("A", "B")
        WorkspaceWebhookFactory.create(workspace_id=batch.workspace_id, enabled=True)

        first = archive_tasks.execute(
            batch.workspace_id, batch.ids("A", "B"), "Bye", actor=batch.agent, event=batch.event()
        )
        deliveries = WebhookDelivery.objects.count()
        entries = activity_count()
        second = archive_tasks.execute(
            batch.workspace_id, batch.ids("A", "B"), "Bye", actor=batch.agent, event=batch.event()
        )

        assert second == first
        assert deliveries == 4  # comment.added and task.archived, per task
        assert WebhookDelivery.objects.count() == deliveries
        assert activity_count() == entries

    def test_a_replay_answers_with_the_tasks_as_they_are_now(self) -> None:
        batch = a_batch("A")
        archive_tasks.execute(
            batch.workspace_id, batch.ids("A"), None, actor=batch.agent, event=batch.event()
        )
        unarchive_task.execute(batch.workspace_id, batch.tasks["A"], actor=batch.agent)

        tasks, _ = archive_tasks.execute(
            batch.workspace_id, batch.ids("A"), None, actor=batch.agent, event=batch.event()
        )

        assert tasks[0].archived_at is None

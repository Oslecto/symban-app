from unittest.mock import patch

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.factories import AgentFactory
from apps.agents.models import ProcessedEvent
from apps.boards.factories import ColumnFactory
from apps.dispatches.domain.events import DispatchEvent
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks.domain.exceptions import (
    ParentArchived,
    ParentIsASubtask,
    ParentNotFound,
    ParentOnAnotherBoard,
    TaskCannotBeItsOwnParent,
    TaskHasSubtasks,
    TaskNotFound,
)
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Task
from apps.tasks.usecases import archive_task, set_task_parent, unarchive_task
from apps.workspaces.factories import WorkspaceFactory, a_person


def _parent_id(task: Task) -> int | None:
    return Task.objects.get(pk=task.pk).parent_id


def _workspace_id(task: Task) -> int:
    return task.column.board.workspace_id


@pytest.fixture
def parent() -> Task:
    return TaskFactory.create(title="K54 — Subtasks")


@pytest.fixture
def child(parent: Task) -> Task:
    return TaskFactory.create(title="K54.1 — Link", column=parent.column)


def _sibling(task: Task, title: str) -> Task:
    return TaskFactory.create(title=title, column=ColumnFactory.create(board=task.column.board))


@pytest.mark.integration
@pytest.mark.django_db
class TestSetTaskParent:
    def test_links_the_task_to_its_parent(self, parent: Task, child: Task) -> None:
        linked = set_task_parent.execute(
            _workspace_id(child), child.pk, parent.pk, actor=a_person()
        )

        assert _parent_id(child) == parent.pk
        assert (linked.pk, linked.parent_id) == (child.pk, parent.pk)

    def test_linking_and_unlinking_keep_the_key(self, parent: Task, child: Task) -> None:
        key = child.key
        set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=a_person())
        linked_key = Task.objects.get(pk=child.pk).key

        set_task_parent.execute(_workspace_id(child), child.pk, None, actor=a_person())

        assert (linked_key, Task.objects.get(pk=child.pk).key) == (key, key)

    def test_the_parent_may_sit_in_another_column_of_the_board(self, child: Task) -> None:
        parent = _sibling(child, "K54")

        set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=a_person())

        assert _parent_id(child) == parent.pk

    def test_records_who_linked_it_on_the_subtask(self, parent: Task, child: Task) -> None:
        editor = a_person()

        set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=editor)

        assert timeline(child.pk) == [
            (
                "edited",
                editor,
                "",
                {
                    "fields": ["parent"],
                    "parent": {"id": parent.pk, "name": "K54 — Subtasks"},
                    "previous_parent": None,
                },
            )
        ]
        assert timeline(parent.pk) == []

    def test_moves_a_subtask_to_another_parent(self, parent: Task, child: Task) -> None:
        other = _sibling(child, "K55")
        set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=a_person())

        set_task_parent.execute(_workspace_id(child), child.pk, other.pk, actor=a_person())

        assert _parent_id(child) == other.pk
        assert timeline(child.pk)[-1][3] == {
            "fields": ["parent"],
            "parent": {"id": other.pk, "name": "K55"},
            "previous_parent": {"id": parent.pk, "name": "K54 — Subtasks"},
        }

    def test_none_removes_the_task_from_its_parent(self, parent: Task, child: Task) -> None:
        set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=a_person())

        unlinked = set_task_parent.execute(_workspace_id(child), child.pk, None, actor=a_person())

        assert _parent_id(child) is None
        assert unlinked.parent_id is None
        assert timeline(child.pk)[-1][3] == {
            "fields": ["parent"],
            "parent": None,
            "previous_parent": {"id": parent.pk, "name": "K54 — Subtasks"},
        }

    def test_publishes_the_edit_and_signals_the_board(self, parent: Task, child: Task) -> None:
        editor = a_person()
        with (
            patch("apps.tasks.usecases.set_task_parent.publish_task_event.execute") as publish,
            patch("apps.tasks.usecases.set_task_parent.task_changed") as changed,
        ):
            set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=editor)

        publish.assert_called_once()
        assert publish.call_args.args == (editor, DispatchEvent.TASK_EDITED, child.pk)
        changed.assert_called_once_with(child.pk)


@pytest.mark.integration
@pytest.mark.django_db
class TestMirrorState:
    def test_idempotent_linking_to_the_same_parent_writes_nothing_more(
        self, parent: Task, child: Task
    ) -> None:
        set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=a_person())
        entries = activity_count()

        with patch("apps.tasks.usecases.set_task_parent.task_changed") as changed:
            set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=a_person())

        assert _parent_id(child) == parent.pk
        assert activity_count() == entries
        changed.assert_not_called()

    def test_idempotent_removing_a_task_with_no_parent_writes_nothing(self, child: Task) -> None:
        set_task_parent.execute(_workspace_id(child), child.pk, None, actor=a_person())

        assert _parent_id(child) is None
        assert timeline(child.pk) == []

    def test_replay_of_an_event_changes_nothing_again(self, parent: Task, child: Task) -> None:
        agent = AgentFactory.create(workspace_id=_workspace_id(child))
        event = agent_event(agent.pk, "link-1")
        set_task_parent.execute(
            _workspace_id(child), child.pk, parent.pk, actor=Actor.agent(agent.pk), event=event
        )
        set_task_parent.execute(_workspace_id(child), child.pk, None, actor=a_person())

        replayed = set_task_parent.execute(
            _workspace_id(child), child.pk, parent.pk, actor=Actor.agent(agent.pk), event=event
        )

        assert _parent_id(child) is None
        assert replayed.parent_id is None
        assert [kind for kind, *_ in timeline(child.pk)] == ["edited", "edited"]
        assert ProcessedEvent.objects.filter(agent_id=agent.pk, event_id="link-1").count() == 1

    def test_a_refused_link_releases_the_event_for_a_retry(self, child: Task) -> None:
        agent = AgentFactory.create(workspace_id=_workspace_id(child))
        event = agent_event(agent.pk, "link-1")

        with pytest.raises(TaskCannotBeItsOwnParent):
            set_task_parent.execute(
                _workspace_id(child), child.pk, child.pk, actor=Actor.agent(agent.pk), event=event
            )

        assert not ProcessedEvent.objects.filter(agent_id=agent.pk, event_id="link-1").exists()


@pytest.mark.integration
@pytest.mark.django_db
class TestRules:
    def test_a_task_cannot_be_its_own_parent(self, child: Task) -> None:
        with pytest.raises(TaskCannotBeItsOwnParent):
            set_task_parent.execute(_workspace_id(child), child.pk, child.pk, actor=a_person())

        assert _parent_id(child) is None

    def test_the_parent_must_be_on_the_same_board(self, child: Task) -> None:
        workspace_id = _workspace_id(child)
        elsewhere = TaskFactory.create(column__board__workspace_id=workspace_id)

        with pytest.raises(ParentOnAnotherBoard):
            set_task_parent.execute(workspace_id, child.pk, elsewhere.pk, actor=a_person())

        assert _parent_id(child) is None
        assert timeline(child.pk) == []

    def test_a_subtask_cannot_be_a_parent(self, parent: Task, child: Task) -> None:
        set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=a_person())
        other = _sibling(child, "K55")

        with pytest.raises(ParentIsASubtask):
            set_task_parent.execute(_workspace_id(child), other.pk, child.pk, actor=a_person())

        assert _parent_id(other) is None

    def test_a_task_with_subtasks_cannot_be_a_subtask(self, parent: Task, child: Task) -> None:
        set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=a_person())
        other = _sibling(child, "K55")

        with pytest.raises(TaskHasSubtasks):
            set_task_parent.execute(_workspace_id(child), parent.pk, other.pk, actor=a_person())

        assert _parent_id(parent) is None

    def test_an_unknown_parent_is_not_found(self, child: Task) -> None:
        with pytest.raises(ParentNotFound):
            set_task_parent.execute(_workspace_id(child), child.pk, 999_999, actor=a_person())

    def test_a_parent_of_another_workspace_is_not_found(self, child: Task) -> None:
        foreign = TaskFactory.create()

        with pytest.raises(ParentNotFound):
            set_task_parent.execute(_workspace_id(child), child.pk, foreign.pk, actor=a_person())

        assert _parent_id(child) is None

    def test_a_task_of_another_workspace_is_not_found(self, parent: Task) -> None:
        foreign = TaskFactory.create()
        other_workspace = WorkspaceFactory.create()

        with pytest.raises(TaskNotFound):
            set_task_parent.execute(other_workspace.pk, foreign.pk, None, actor=a_person())
        with pytest.raises(TaskNotFound):
            set_task_parent.execute(_workspace_id(parent), foreign.pk, parent.pk, actor=a_person())

        assert _parent_id(foreign) is None


@pytest.mark.integration
@pytest.mark.django_db
class TestArchivedParent:
    def test_an_archived_task_cannot_take_subtasks(self, parent: Task, child: Task) -> None:
        archive_task.execute(_workspace_id(parent), parent.pk, actor=a_person())

        with pytest.raises(ParentArchived):
            set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=a_person())

        assert _parent_id(child) is None

    def test_a_subtask_of_a_parent_archived_since_can_still_leave_it(
        self, parent: Task, child: Task
    ) -> None:
        set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=a_person())
        archive_task.execute(_workspace_id(parent), parent.pk, actor=a_person())

        set_task_parent.execute(_workspace_id(child), child.pk, None, actor=a_person())

        assert _parent_id(child) is None

    def test_idempotent_relinking_to_its_archived_parent_changes_nothing(
        self, parent: Task, child: Task
    ) -> None:
        set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=a_person())
        archive_task.execute(_workspace_id(parent), parent.pk, actor=a_person())
        unarchive_task.execute(_workspace_id(child), child.pk, actor=a_person())
        entries = activity_count()

        linked = set_task_parent.execute(
            _workspace_id(child), child.pk, parent.pk, actor=a_person()
        )

        assert linked.parent_id == parent.pk
        assert activity_count() == entries


@pytest.mark.integration
@pytest.mark.django_db
class TestNoOpAndRaces:
    def test_replay_of_a_no_op_event_answers_with_the_task(self, parent: Task, child: Task) -> None:
        agent = AgentFactory.create(workspace_id=_workspace_id(child))
        set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=a_person())
        event = agent_event(agent.pk, "same-1")

        first, second = (
            set_task_parent.execute(
                _workspace_id(child), child.pk, parent.pk, actor=Actor.agent(agent.pk), event=event
            )
            for _ in range(2)
        )

        assert (first.parent_id, second.parent_id) == (parent.pk, parent.pk)
        assert ProcessedEvent.objects.filter(agent_id=agent.pk, event_id="same-1").count() == 1

    # The read before the lock can be stale: these fake that read (the
    # gateway, per the mock policy) to reach what a concurrent change does.
    def test_a_task_deleted_after_the_read_is_not_found(self, parent: Task, child: Task) -> None:
        workspace_id = _workspace_id(child)
        stale = Task.objects.get(pk=child.pk)
        Task.objects.filter(pk=child.pk).delete()

        with (
            patch("apps.tasks.gateways.task_gateway.find_task", return_value=stale),
            pytest.raises(TaskNotFound),
        ):
            set_task_parent.execute(workspace_id, child.pk, parent.pk, actor=a_person())

    def test_a_link_made_meanwhile_is_not_written_again(self, parent: Task, child: Task) -> None:
        stale = Task.objects.get(pk=child.pk)
        set_task_parent.execute(_workspace_id(child), child.pk, parent.pk, actor=a_person())
        entries = activity_count()

        with patch("apps.tasks.gateways.task_gateway.find_task", return_value=stale):
            linked = set_task_parent.execute(
                _workspace_id(child), child.pk, parent.pk, actor=a_person()
            )

        assert linked.parent_id == parent.pk
        assert activity_count() == entries

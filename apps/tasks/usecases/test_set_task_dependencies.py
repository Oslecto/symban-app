from unittest.mock import patch

import pytest
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent, agent_event
from apps.agents.domain.exceptions import AgentError
from apps.agents.factories import AgentFactory
from apps.agents.models import ProcessedEvent
from apps.boards.factories import BoardFactory
from apps.dispatches.domain.events import DispatchEvent
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks._subtask_helpers import Family, a_family
from apps.tasks.domain.dependencies import Dependency
from apps.tasks.domain.exceptions import (
    DependencyArchived,
    DependencyCycle,
    DependencyIsTheParent,
    DependencyNotFound,
    DependencyOnAnotherBoard,
    TaskCannotDependOnItself,
    TaskNotFound,
    TooManyDependencies,
)
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Task, TaskDependency
from apps.tasks.usecases import set_task_dependencies
from apps.workspaces.factories import a_person


def _ids(task: Task) -> list[int]:
    links = TaskDependency.objects.filter(task=task).order_by("pk")
    return list(links.values_list("depends_on_id", flat=True))


@pytest.fixture
def family(db: None) -> Family:
    return a_family()


@pytest.fixture
def task(family: Family) -> Task:
    return TaskFactory.create(title="Ship", key="K231", column=family.todo)


@pytest.fixture
def first(family: Family) -> Task:
    return TaskFactory.create(title="Build", key="K230", column=family.doing)


@pytest.fixture
def second(family: Family) -> Task:
    return TaskFactory.create(title="Test", key="K232", column=family.done)


def _set(
    family: Family,
    task: Task,
    ids: list[int],
    actor: Actor | None = None,
    event: AgentEvent | None = None,
) -> tuple[Dependency, ...]:
    return set_task_dependencies.execute(
        family.workspace_id, task.pk, ids, actor=actor or a_person(), event=event
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestSetTaskDependencies:
    def test_sets_the_whole_list_and_answers_with_it(
        self, family: Family, task: Task, first: Task, second: Task
    ) -> None:
        dependencies = _set(family, task, [first.pk, second.pk])

        assert _ids(task) == [first.pk, second.pk]
        assert dependencies == (
            Dependency(first.pk, "K230", "Build", family.doing.pk, "Doing", done=False),
            Dependency(second.pk, "K232", "Test", family.done.pk, "Pronto", done=True),
        )

    def test_a_new_list_replaces_the_old_one(
        self, family: Family, task: Task, first: Task, second: Task
    ) -> None:
        _set(family, task, [first.pk])

        _set(family, task, [second.pk])

        assert _ids(task) == [second.pk]

    def test_an_empty_list_clears(self, family: Family, task: Task, first: Task) -> None:
        _set(family, task, [first.pk])

        assert _set(family, task, []) == ()
        assert _ids(task) == []

    def test_records_one_entry_per_dependency_added_and_removed(
        self, family: Family, task: Task, first: Task, second: Task
    ) -> None:
        editor = a_person()
        _set(family, task, [first.pk], actor=editor)

        _set(family, task, [second.pk], actor=editor)

        assert timeline(task.pk) == [
            (
                "edited",
                editor,
                "",
                {
                    "fields": ["depends_on"],
                    "dependency": {"id": first.pk, "key": "K230", "name": "Build"},
                    "added": True,
                },
            ),
            (
                "edited",
                editor,
                "",
                {
                    "fields": ["depends_on"],
                    "dependency": {"id": first.pk, "key": "K230", "name": "Build"},
                    "added": False,
                },
            ),
            (
                "edited",
                editor,
                "",
                {
                    "fields": ["depends_on"],
                    "dependency": {"id": second.pk, "key": "K232", "name": "Test"},
                    "added": True,
                },
            ),
        ]
        assert timeline(first.pk) == []

    def test_publishes_each_entry_and_signals_the_board(
        self, family: Family, task: Task, first: Task, second: Task
    ) -> None:
        editor = a_person()
        module = "apps.tasks.usecases.set_task_dependencies"
        with (
            patch(f"{module}.publish_task_event.execute") as publish,
            patch(f"{module}.task_changed") as changed,
        ):
            _set(family, task, [first.pk, second.pk], actor=editor)

        assert [call.args for call in publish.call_args_list] == [
            (editor, DispatchEvent.TASK_EDITED, task.pk),
            (editor, DispatchEvent.TASK_EDITED, task.pk),
        ]
        changed.assert_called_once_with(task.pk)

    def test_repeats_in_the_list_count_once(self, family: Family, task: Task, first: Task) -> None:
        _set(family, task, [first.pk, first.pk])

        assert _ids(task) == [first.pk]

    def test_unknown_task(self, family: Family, first: Task) -> None:
        with pytest.raises(TaskNotFound):
            set_task_dependencies.execute(
                family.workspace_id, first.pk + 1000, [first.pk], actor=a_person()
            )

    def test_a_task_deleted_after_the_read_is_not_found(
        self, family: Family, task: Task, first: Task
    ) -> None:
        # The read before the lock can be stale: fake that read (the gateway,
        # per the mock policy) to reach what a concurrent delete does.
        stale = Task.objects.select_related("column").get(pk=task.pk)
        Task.objects.filter(pk=task.pk).delete()

        with (
            patch("apps.tasks.gateways.task_gateway.find_task", return_value=stale),
            pytest.raises(TaskNotFound),
        ):
            _set(family, task, [first.pk])

    def test_an_agent_of_another_board_is_refused(
        self, family: Family, task: Task, first: Task
    ) -> None:
        board = BoardFactory.create(workspace_id=family.workspace_id)
        stranger = AgentFactory.create(workspace_id=family.workspace_id, board=board)

        with pytest.raises(AgentError):
            _set(family, task, [first.pk], actor=Actor.agent(stranger.pk))

        assert _ids(task) == []


@pytest.mark.integration
@pytest.mark.django_db
class TestRefusals:
    def test_itself(self, family: Family, task: Task) -> None:
        with pytest.raises(TaskCannotDependOnItself):
            _set(family, task, [task.pk])

    def test_a_task_of_another_board(self, family: Family, task: Task) -> None:
        elsewhere = TaskFactory.create(column__board__workspace_id=family.workspace_id)

        with pytest.raises(DependencyOnAnotherBoard):
            _set(family, task, [elsewhere.pk])

    def test_a_task_of_another_workspace_is_not_found(self, family: Family, task: Task) -> None:
        with pytest.raises(DependencyNotFound):
            _set(family, task, [TaskFactory.create().pk])

    def test_an_archived_task(self, family: Family, task: Task) -> None:
        archived = family.subtask("Old", family.doing, archived=True)

        with pytest.raises(DependencyArchived, match=f"{archived.key} is archived"):
            _set(family, task, [archived.pk])

        assert _ids(task) == []

    def test_a_dependency_archived_later_stays_in_the_list(
        self, family: Family, task: Task, first: Task, second: Task
    ) -> None:
        _set(family, task, [first.pk])
        Task.objects.filter(pk=first.pk).update(archived_at=timezone.now(), position=None)

        dependencies = _set(family, task, [first.pk, second.pk])

        assert _ids(task) == [first.pk, second.pk]
        assert [d.id for d in dependencies] == [first.pk, second.pk]

    def test_one_archived_from_the_last_column_is_out_of_sight_and_kept(
        self, family: Family, task: Task, first: Task, second: Task
    ) -> None:
        # K277: done and archived, it no longer shows, so a list sent without
        # it (the detail's forms, an agent after get_task) leaves its link;
        # restoring the task brings it back.
        _set(family, task, [first.pk, second.pk])
        Task.objects.filter(pk=second.pk).update(archived_at=timezone.now(), position=None)
        entries = activity_count()

        dependencies = _set(family, task, [first.pk])
        again = _set(family, task, [first.pk, second.pk])

        assert [d.id for d in dependencies] == [d.id for d in again] == [first.pk]
        assert (_ids(task), activity_count()) == ([first.pk, second.pk], entries)

    def test_its_own_parent(self, family: Family) -> None:
        subtask = family.subtask("K54.1", family.todo)

        with pytest.raises(DependencyIsTheParent):
            _set(family, subtask, [family.parent.pk])

    def test_a_direct_cycle(self, family: Family, task: Task, first: Task) -> None:
        _set(family, first, [task.pk])

        with pytest.raises(DependencyCycle, match="K230 already depends on K231"):
            _set(family, task, [first.pk])

    def test_a_cycle_through_a_chain(
        self, family: Family, task: Task, first: Task, second: Task
    ) -> None:
        _set(family, first, [second.pk])
        _set(family, second, [task.pk])

        with pytest.raises(DependencyCycle, match="K230 already depends on K231"):
            _set(family, task, [first.pk])

    def test_more_than_ten(self, family: Family, task: Task) -> None:
        others = [TaskFactory.create(column=family.todo).pk for _ in range(11)]

        with pytest.raises(TooManyDependencies):
            _set(family, task, others)

    def test_a_refusal_changes_nothing(
        self, family: Family, task: Task, first: Task, second: Task
    ) -> None:
        _set(family, task, [first.pk])
        _set(family, second, [task.pk])
        entries = activity_count()

        with pytest.raises(DependencyCycle):
            _set(family, task, [second.pk])

        assert _ids(task) == [first.pk]
        assert activity_count() == entries


@pytest.mark.integration
@pytest.mark.django_db
class TestIdempotency:
    def test_idempotent_the_same_list_writes_nothing_more(
        self, family: Family, task: Task, first: Task
    ) -> None:
        _set(family, task, [first.pk])
        entries = activity_count()

        with patch("apps.tasks.usecases.set_task_dependencies.task_changed") as changed:
            again = _set(family, task, [first.pk])

        assert [d.id for d in again] == [first.pk]
        assert activity_count() == entries
        changed.assert_not_called()

    def test_replay_of_an_event_changes_nothing_again(
        self, family: Family, task: Task, first: Task
    ) -> None:
        agent = AgentFactory.create(workspace_id=family.workspace_id, board_id=family.board_id)
        dev = Actor.agent(agent.pk)
        event = agent_event(agent.pk, "deps-1")
        _set(family, task, [first.pk], actor=dev, event=event)
        _set(family, task, [], actor=a_person())

        replayed = _set(family, task, [first.pk], actor=dev, event=event)

        assert replayed == ()
        assert _ids(task) == []
        assert [p["added"] for _, _, _, p in timeline(task.pk)] == [True, False]
        assert ProcessedEvent.objects.filter(agent_id=agent.pk, event_id="deps-1").count() == 1

    def test_a_refused_call_releases_the_event_for_a_retry(
        self, family: Family, task: Task, first: Task
    ) -> None:
        agent = AgentFactory.create(workspace_id=family.workspace_id, board_id=family.board_id)
        event = agent_event(agent.pk, "deps-1")

        with pytest.raises(TaskCannotDependOnItself):
            _set(family, task, [task.pk], actor=Actor.agent(agent.pk), event=event)
        _set(family, task, [first.pk], actor=Actor.agent(agent.pk), event=event)

        assert _ids(task) == [first.pk]

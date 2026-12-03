"""move_task with dependencies (K212.2): a blocked task does not move right."""

import pytest
from django.utils import timezone

from apps.boards.domain.column_names import ColumnName
from apps.tasks._activity_helpers import activity_count
from apps.tasks._subtask_helpers import Family, a_family
from apps.tasks.domain.exceptions import TaskBlocked
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Task
from apps.tasks.usecases import move_task, set_task_dependencies
from apps.workspaces.factories import a_person

BLOCKED = (
    "K231 is blocked by K230. It can move right once K230 reaches Pronto, "
    "or after the dependency is removed (set_task_dependencies)."
)


@pytest.fixture
def family(db: None) -> Family:
    return a_family()


@pytest.fixture
def dependency(family: Family) -> Task:
    return TaskFactory.create(title="Build", key="K230", column=family.doing)


@pytest.fixture
def task(family: Family, dependency: Task) -> Task:
    task = TaskFactory.create(title="Ship", key="K231", column=family.todo)
    set_task_dependencies.execute(family.workspace_id, task.pk, [dependency.pk], actor=a_person())
    return task


def _move(
    family: Family, task: Task, column: int | ColumnName, position: int | None = None
) -> Task:
    return move_task.execute(family.workspace_id, task.pk, column, position, actor=a_person())


@pytest.mark.integration
@pytest.mark.django_db
class TestBlockedTaskMovingRight:
    def test_is_refused_with_what_it_waits_for(self, family: Family, task: Task) -> None:
        entries = activity_count()

        with pytest.raises(TaskBlocked) as refused:
            _move(family, task, family.doing.pk)

        assert str(refused.value) == BLOCKED
        task.refresh_from_db()
        assert (task.column_id, activity_count()) == (family.todo.pk, entries)

    def test_is_refused_by_column_name_too(self, family: Family, task: Task) -> None:
        with pytest.raises(TaskBlocked):
            _move(family, task, ColumnName("Pronto"))

        task.refresh_from_db()
        assert task.column_id == family.todo.pk

    def test_moves_once_the_dependency_reaches_the_last_column(
        self, family: Family, task: Task, dependency: Task
    ) -> None:
        _move(family, dependency, family.done.pk)

        _move(family, task, family.doing.pk)

        task.refresh_from_db()
        assert task.column_id == family.doing.pk

    def test_an_archived_dependency_not_done_still_blocks(
        self, family: Family, task: Task, dependency: Task
    ) -> None:
        # K277 hides only the ones archived from the last column.
        Task.objects.filter(pk=dependency.pk).update(archived_at=timezone.now(), position=None)

        with pytest.raises(TaskBlocked):
            _move(family, task, family.doing.pk)

    def test_blocks_again_when_the_dependency_leaves_the_last_column(
        self, family: Family, task: Task, dependency: Task
    ) -> None:
        _move(family, dependency, family.done.pk)
        _move(family, task, family.doing.pk)
        _move(family, dependency, family.doing.pk)

        with pytest.raises(TaskBlocked):
            _move(family, task, family.done.pk)

        task.refresh_from_db()
        assert task.column_id == family.doing.pk

    def test_moves_once_the_dependency_is_removed(self, family: Family, task: Task) -> None:
        set_task_dependencies.execute(family.workspace_id, task.pk, [], actor=a_person())

        _move(family, task, family.doing.pk)

        task.refresh_from_db()
        assert task.column_id == family.doing.pk


@pytest.mark.integration
@pytest.mark.django_db
class TestBlockedTaskMovingLeftOrWithinItsColumn:
    def test_moves_left(self, family: Family, dependency: Task) -> None:
        task = TaskFactory.create(title="Ship", key="K231", column=family.doing)
        set_task_dependencies.execute(
            family.workspace_id, task.pk, [dependency.pk], actor=a_person()
        )

        _move(family, task, family.todo.pk)

        task.refresh_from_db()
        assert task.column_id == family.todo.pk

    def test_reorders_within_its_column(self, family: Family, task: Task) -> None:
        # The family's parent K54 is at the top of To do; the task below it.
        _move(family, task, family.todo.pk, 0)

        task.refresh_from_db()
        assert (task.column_id, task.position) == (family.todo.pk, 0)

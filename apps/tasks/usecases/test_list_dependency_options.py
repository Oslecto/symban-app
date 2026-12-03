import pytest
from django.utils import timezone

from apps.tasks._subtask_helpers import a_family
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import list_dependency_options, set_task_dependencies
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestListDependencyOptions:
    def test_offers_the_boards_open_tasks_by_column_left_to_right(self) -> None:
        family = a_family()
        task = family.subtask("K54.1", family.doing)
        doing = TaskFactory.create(title="Build", key="K230", column=family.doing)
        current = TaskFactory.create(title="Spec", key="K229", column=family.todo)
        TaskFactory.create(title="Done", column=family.done)
        TaskFactory.create(
            title="Old", column=family.todo, position=None, archived_at=timezone.now()
        )
        TaskFactory.create(title="Other board", column__board__workspace_id=family.workspace_id)
        set_task_dependencies.execute(family.workspace_id, task.pk, [current.pk], actor=a_person())

        groups = list_dependency_options.execute(family.workspace_id, task.pk)

        # Neither the task, its parent K54 (To do), the one it already depends
        # on, the done, the archived nor another board's.
        assert [(g.column_name, [(o.key, o.title) for o in g.options]) for g in groups] == [
            ("Doing", [("K230", "Build")]),
        ]
        assert groups[0].options[0].id == doing.pk

    def test_a_task_of_another_workspace_is_not_found(self) -> None:
        task = TaskFactory.create()

        with pytest.raises(TaskNotFound):
            list_dependency_options.execute(WorkspaceFactory.create().pk, task.pk)

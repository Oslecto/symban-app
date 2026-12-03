import pytest
from django.utils import timezone

from apps.tasks._subtask_helpers import a_family
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import list_parent_options
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestListParentOptions:
    def test_a_lone_task_may_pick_any_task_of_its_board_that_is_not_a_subtask(self) -> None:
        family = a_family()
        lone = TaskFactory.create(title="Lone", column=family.doing)
        family.subtask("K54.1", family.doing)
        family.subtask("K54.2", family.todo, archived=True)
        TaskFactory.create(
            title="Old", column=family.todo, position=None, archived_at=timezone.now()
        )
        TaskFactory.create(title="Other board", column__board__workspace_id=family.workspace_id)

        options = list_parent_options.execute(family.workspace_id, lone.pk)

        assert [(o.id, o.title) for o in options] == [(family.parent.pk, "K54")]

    def test_a_subtask_or_a_parent_gets_no_picker(self) -> None:
        family = a_family()
        child = family.subtask("K54.1", family.doing)
        TaskFactory.create(title="Lone", column=family.todo)

        assert list_parent_options.execute(family.workspace_id, child.pk) == []
        assert list_parent_options.execute(family.workspace_id, family.parent.pk) == []

    def test_a_task_of_another_workspace_is_not_found(self) -> None:
        family = a_family()

        with pytest.raises(TaskNotFound):
            list_parent_options.execute(WorkspaceFactory.create().pk, family.parent.pk)

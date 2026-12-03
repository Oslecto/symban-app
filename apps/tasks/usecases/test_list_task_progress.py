import pytest

from apps.boards.domain.exceptions import BoardNotFound
from apps.tasks._subtask_helpers import a_family
from apps.tasks.domain.subtasks import Progress
from apps.tasks.usecases import list_task_progress
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestListTaskProgress:
    def test_maps_each_parent_of_the_board_to_its_progress(self) -> None:
        family = a_family()
        family.subtask("K54.1", family.done, archived=True)
        waiting = family.subtask("K54.2", family.doing)
        family.subtask("K54.3", family.todo, archived=True)
        family.wait_on(waiting)

        progress = list_task_progress.execute(family.workspace_id, family.board_id)

        assert progress == {family.parent.pk: Progress(done=1, total=2, waiting=1)}

    def test_a_board_without_subtasks_has_none(self) -> None:
        family = a_family()

        assert list_task_progress.execute(family.workspace_id, family.board_id) == {}

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        family = a_family()

        with pytest.raises(BoardNotFound):
            list_task_progress.execute(WorkspaceFactory.create().pk, family.board_id)

import pytest

from apps.boards.domain.exceptions import BoardNotFound
from apps.tasks.domain.exceptions import TaskKeyNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import find_task_by_key
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestFindTaskByKey:
    def test_is_the_task_of_that_board_with_that_key(self) -> None:
        task = TaskFactory.create(key="K7")
        TaskFactory.create(key="K7")  # the same key on another board

        found = find_task_by_key.execute(task.board.workspace_id, task.board_id, "K7")

        assert found == task.pk

    def test_a_missing_key_names_the_key_and_the_board(self) -> None:
        task = TaskFactory.create(key="K7", column__board__name="Kanban IA")

        with pytest.raises(TaskKeyNotFound, match=r'^Task K8 not found on board "Kanban IA"\.$'):
            find_task_by_key.execute(task.board.workspace_id, task.board_id, "K8")

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        task = TaskFactory.create(key="K7")

        with pytest.raises(BoardNotFound):
            find_task_by_key.execute(WorkspaceFactory.create().id, task.board_id, "K7")

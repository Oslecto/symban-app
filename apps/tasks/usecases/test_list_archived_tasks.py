import pytest

from apps.boards._column_helpers import new_board
from apps.boards.domain.exceptions import BoardNotFound
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import archive_task, create_task, list_archived_tasks
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestListArchivedTasks:
    def test_lists_only_the_archived_tasks_newest_first_with_their_column(self) -> None:
        workspace_id, board_id, (todo, doing, _) = new_board()
        first, kept = (
            create_task.execute(workspace_id, todo, TaskData(title=t), actor=a_person()).id
            for t in ("First", "Kept")
        )
        second = create_task.execute(
            workspace_id, doing, TaskData(title="Second"), actor=a_person()
        ).id
        archive_task.execute(workspace_id, first, actor=a_person())
        archive_task.execute(workspace_id, second, actor=a_person())

        archived = list_archived_tasks.execute(workspace_id, board_id)

        assert [(t.id, t.column.name) for t in archived] == [(second, "Doing"), (first, "To do")]
        assert kept not in [t.id for t in archived]

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        _, board_id, _ = new_board()

        with pytest.raises(BoardNotFound):
            list_archived_tasks.execute(WorkspaceFactory.create().id, board_id)

import pytest

from apps.boards.domain.exceptions import BoardNotFound
from apps.tasks._tag_helpers import another_board, task_on, task_with_agent
from apps.tasks.usecases import add_tag, create_tag, list_tags
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestListTags:
    def test_returns_creation_order_and_how_many_tasks_carry_each(self) -> None:
        task, _agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        other = task_on(task.board)
        p0 = create_tag.execute(workspace_id, task.board_id, "P0", "red", actor=actor)
        create_tag.execute(workspace_id, task.board_id, "P1", "amber", actor=actor)
        add_tag.execute(workspace_id, task.id, p0.id, actor=actor)
        add_tag.execute(workspace_id, other.id, p0.id, actor=actor)

        listed = list_tags.execute(workspace_id, task.board_id)

        assert [(tag.name, tag.color, tag.task_count) for tag in listed] == [
            ("P0", "red", 2),
            ("P1", "amber", 0),
        ]
        assert list_tags.execute(workspace_id, another_board(workspace_id).id) == []

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        task, _agent, _actor = task_with_agent()

        with pytest.raises(BoardNotFound):
            list_tags.execute(WorkspaceFactory.create().id, task.board_id)

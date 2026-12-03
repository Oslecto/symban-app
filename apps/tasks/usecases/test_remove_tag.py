import pytest

from apps.tasks._tag_helpers import another_board, task_with_agent
from apps.tasks.domain.exceptions import TagNotOnBoard, TaskNotFound
from apps.tasks.models import TaskTag
from apps.tasks.usecases import add_tag, create_tag, remove_tag
from apps.workspaces.factories import a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestRemoveTag:
    def test_is_idempotent(self) -> None:
        task, _agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        created = create_tag.execute(workspace_id, task.board_id, "P0", "red", actor=actor)
        kept = create_tag.execute(workspace_id, task.board_id, "P1", "blue", actor=actor)
        add_tag.execute(workspace_id, task.id, created.id, actor=actor)
        add_tag.execute(workspace_id, task.id, kept.id, actor=actor)

        first = remove_tag.execute(workspace_id, task.id, created.id, actor=actor)
        second = remove_tag.execute(workspace_id, task.id, created.id, actor=actor)

        assert [tag.name for tag in first] == ["P1"]
        assert second == first
        assert TaskTag.objects.filter(task=task).count() == 1

    def test_a_tag_from_another_board_is_rejected(self) -> None:
        task, _agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        foreign = create_tag.execute(
            workspace_id, another_board(workspace_id).id, "Q4", "teal", actor=a_person()
        )

        with pytest.raises(TagNotOnBoard, match=r"^tag_not_on_board$"):
            remove_tag.execute(workspace_id, task.id, foreign.id, actor=actor)
        with pytest.raises(TagNotOnBoard, match=r"^tag_not_on_board$"):
            remove_tag.execute(workspace_id, task.id, foreign.id + 999_999, actor=actor)
        with pytest.raises(TaskNotFound, match=r"^Task not found\.$"):
            remove_tag.execute(workspace_id, task.id + 999_999, foreign.id, actor=actor)

        assert TaskTag.objects.filter(task=task).count() == 0

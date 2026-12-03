import pytest

from apps.tasks._tag_helpers import another_board, task_with_agent
from apps.tasks.domain.exceptions import TagNotOnBoard, TaskNotFound, TaskTagLimit
from apps.tasks.domain.tags import MAX_TAGS_PER_TASK
from apps.tasks.models import TaskTag
from apps.tasks.usecases import add_tag, create_tag, get_task
from apps.workspaces.factories import a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestAddTag:
    def test_is_idempotent_and_get_task_returns_tags_in_board_order(self) -> None:
        task, _agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        first = create_tag.execute(workspace_id, task.board_id, "P0", "red", actor=actor)
        second = create_tag.execute(workspace_id, task.board_id, "Blocked", "slate", actor=actor)

        attached = add_tag.execute(workspace_id, task.id, second.id, actor=actor)
        again = add_tag.execute(workspace_id, task.id, second.id, actor=actor)
        both = add_tag.execute(workspace_id, task.id, first.id, actor=actor)

        assert again == attached
        assert [(tag.name, tag.color) for tag in both] == [("P0", "red"), ("Blocked", "slate")]
        assert TaskTag.objects.filter(task=task).count() == 2
        assert TaskTag.objects.get(task=task, tag_id=second.id).created_by_agent_id == actor.id
        detail = get_task.execute(workspace_id, task.id)
        assert [(tag.id, tag.name) for tag in detail.tags] == [
            (first.id, "P0"),
            (second.id, "Blocked"),
        ]

    def test_a_tag_from_another_board_is_rejected(self) -> None:
        task, _agent, _actor = task_with_agent()
        workspace_id = task.board.workspace_id
        person = a_person()
        foreign_board = another_board(workspace_id)
        foreign = create_tag.execute(workspace_id, foreign_board.id, "Q4", "teal", actor=person)

        with pytest.raises(TagNotOnBoard, match=r"^tag_not_on_board$"):
            add_tag.execute(workspace_id, task.id, foreign.id, actor=person)
        with pytest.raises(TagNotOnBoard, match=r"^tag_not_on_board$"):
            add_tag.execute(workspace_id, task.id, foreign.id + 9999, actor=person)

        assert TaskTag.objects.filter(task=task).count() == 0

    def test_the_twentieth_tag_is_the_last(self) -> None:
        task, _agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        tags = [
            create_tag.execute(workspace_id, task.board_id, f"T{number}", "violet", actor=actor)
            for number in range(MAX_TAGS_PER_TASK)
        ]
        for tag in tags:
            add_tag.execute(workspace_id, task.id, tag.id, actor=actor)
        extra = create_tag.execute(workspace_id, task.board_id, "extra", "pink", actor=actor)

        with pytest.raises(TaskTagLimit, match=r"^task_tag_limit$"):
            add_tag.execute(workspace_id, task.id, extra.id, actor=actor)

        assert TaskTag.objects.filter(task=task).count() == MAX_TAGS_PER_TASK

    def test_a_missing_task_is_not_found(self) -> None:
        task, _agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        created = create_tag.execute(workspace_id, task.board_id, "P0", "red", actor=actor)

        with pytest.raises(TaskNotFound, match=r"^Task not found\.$"):
            add_tag.execute(workspace_id, task.id + 999_999, created.id, actor=actor)

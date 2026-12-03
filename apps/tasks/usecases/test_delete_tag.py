import pytest

from apps.agents.domain.events import agent_event
from apps.tasks._tag_helpers import task_with_agent
from apps.tasks.domain.exceptions import TagNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Tag, Task, TaskTag
from apps.tasks.usecases import add_tag, create_tag, delete_tag


@pytest.mark.integration
@pytest.mark.django_db
class TestDeleteTag:
    def test_removes_the_tag_from_every_task_and_a_replay_deletes_nothing_more(self) -> None:
        task, agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        other = TaskFactory.create(column=task.column, board=task.board)
        created = create_tag.execute(workspace_id, task.board_id, "P0", "red", actor=actor)
        add_tag.execute(workspace_id, task.id, created.id, actor=actor)
        add_tag.execute(workspace_id, other.id, created.id, actor=actor)
        event = agent_event(agent.id, "d1")

        first = delete_tag.execute(workspace_id, created.id, actor=actor, event=event)
        second = delete_tag.execute(workspace_id, created.id, actor=actor, event=event)

        assert first.removed_from_tasks == 2
        assert second == first
        assert Tag.objects.filter(pk=created.id).count() == 0
        assert TaskTag.objects.filter(tag_id=created.id).count() == 0
        assert Task.objects.filter(pk=task.id).exists()

    def test_a_missing_tag_does_not_use_up_its_event_id(self) -> None:
        task, agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        event = agent_event(agent.id, "d1")

        with pytest.raises(TagNotFound, match=r"^Tag not found\.$"):
            delete_tag.execute(workspace_id, 1, actor=actor, event=event)

        created = create_tag.execute(workspace_id, task.board_id, "P0", "red", actor=actor)
        deleted = delete_tag.execute(workspace_id, created.id, actor=actor, event=event)
        assert deleted.removed_from_tasks == 0
        plain = create_tag.execute(workspace_id, task.board_id, "P1", "blue", actor=actor)
        assert delete_tag.execute(workspace_id, plain.id, actor=actor).removed_from_tasks == 0

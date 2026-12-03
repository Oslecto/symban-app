import pytest

from apps.agents.domain.events import agent_event
from apps.tasks._tag_helpers import task_with_agent
from apps.tasks.domain.exceptions import DuplicateTagName, TagChangeRequired, TagNotFound
from apps.tasks.models import Tag
from apps.tasks.usecases import create_tag, update_tag


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateTag:
    def test_renames_and_recolours_the_same_row(self) -> None:
        task, agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        created = create_tag.execute(workspace_id, task.board_id, "P0", "red", actor=actor)

        updated = update_tag.execute(
            workspace_id,
            created.id,
            "P0 high",
            None,
            actor=actor,
            event=agent_event(agent.id, "u1"),
        )
        recolored = update_tag.execute(
            workspace_id, created.id, None, "BLUE", actor=actor, event=agent_event(agent.id, "u2")
        )

        assert (updated.name, updated.color) == ("P0 high", "red")
        assert (recolored.name, recolored.color) == ("P0 high", "blue")
        assert Tag.objects.filter(board_id=task.board_id).count() == 1

    def test_replay_returns_the_first_result(self) -> None:
        task, agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        created = create_tag.execute(workspace_id, task.board_id, "P0", "red", actor=actor)
        event = agent_event(agent.id, "u1")

        first = update_tag.execute(
            workspace_id, created.id, "P1", "amber", actor=actor, event=event
        )
        second = update_tag.execute(
            workspace_id, created.id, "P2", "green", actor=actor, event=event
        )

        assert second == first
        assert Tag.objects.get(pk=created.id).name == "P1"

    def test_the_same_name_ignoring_case_is_a_duplicate_unless_it_is_this_tag(self) -> None:
        task, _agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        create_tag.execute(workspace_id, task.board_id, "P0", "red", actor=actor)
        other = create_tag.execute(workspace_id, task.board_id, "P1", "blue", actor=actor)

        with pytest.raises(DuplicateTagName, match=r"^duplicate_name$"):
            update_tag.execute(workspace_id, other.id, "p0", None, actor=actor)
        renamed = update_tag.execute(workspace_id, other.id, "p1", None, actor=actor)

        assert renamed.name == "p1"

    def test_nothing_to_change_and_a_missing_tag(self) -> None:
        task, agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        created = create_tag.execute(workspace_id, task.board_id, "P0", "red", actor=actor)
        event = agent_event(agent.id, "u1")

        with pytest.raises(TagChangeRequired, match=r"^Give a name, a color or both\.$"):
            update_tag.execute(workspace_id, created.id, None, None, actor=actor, event=event)
        with pytest.raises(TagNotFound, match=r"^Tag not found\.$"):
            update_tag.execute(workspace_id, created.id + 1, "P1", None, actor=actor, event=event)

        updated = update_tag.execute(workspace_id, created.id, "P1", None, actor=actor, event=event)
        assert updated.name == "P1"

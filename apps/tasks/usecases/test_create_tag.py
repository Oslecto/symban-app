import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import ActingAgentOnAnotherBoard
from apps.agents.factories import AgentFactory
from apps.boards.domain.exceptions import BoardNotFound
from apps.tasks._tag_helpers import another_board, task_with_agent
from apps.tasks.domain.exceptions import (
    BoardTagLimit,
    DuplicateTagName,
    EmptyTagName,
    InvalidTagColor,
)
from apps.tasks.domain.tags import MAX_TAGS_PER_BOARD
from apps.tasks.models import Tag
from apps.tasks.usecases import create_tag
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateTag:
    def test_stores_the_normalised_name_colour_and_creator(self) -> None:
        task, agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id

        created = create_tag.execute(
            workspace_id,
            task.board_id,
            "  P0   high ",
            " Violet ",
            actor=actor,
            event=agent_event(agent.id, "t1"),
        )
        second = create_tag.execute(
            workspace_id,
            task.board_id,
            "P1",
            "amber",
            actor=actor,
            event=agent_event(agent.id, "t2"),
        )

        row = Tag.objects.get(pk=created.id)
        assert (created.name, created.color) == ("P0 high", "violet")
        assert (row.position, row.created_by_agent_id, row.created_by_person_id) == (
            0,
            agent.id,
            None,
        )
        assert Tag.objects.get(pk=second.id).position == 1

    def test_replay_returns_the_first_tag_and_creates_none(self) -> None:
        task, agent, actor = task_with_agent()
        event = agent_event(agent.id, "t1")
        arguments = (task.board.workspace_id, task.board_id, "P0", "red")

        first = create_tag.execute(*arguments, actor=actor, event=event)
        second = create_tag.execute(
            task.board.workspace_id, task.board_id, "Other", "blue", actor=actor, event=event
        )

        assert second == first
        assert Tag.objects.filter(board_id=task.board_id).count() == 1

    def test_a_duplicate_does_not_use_up_its_event_id(self) -> None:
        task, agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        create_tag.execute(workspace_id, task.board_id, "P0", "red", actor=actor)
        event = agent_event(agent.id, "again")

        with pytest.raises(DuplicateTagName, match=r"^duplicate_name$"):
            create_tag.execute(
                workspace_id, task.board_id, " p0 ", "blue", actor=actor, event=event
            )

        created = create_tag.execute(
            workspace_id, task.board_id, "P1", "blue", actor=actor, event=event
        )
        assert created.name == "P1"

    def test_a_blank_name_and_a_bad_colour_create_nothing(self) -> None:
        task, _agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id

        with pytest.raises(EmptyTagName, match=r"^empty_name$"):
            create_tag.execute(workspace_id, task.board_id, "  ", "red", actor=actor)
        with pytest.raises(InvalidTagColor, match=r"^invalid_color$"):
            create_tag.execute(workspace_id, task.board_id, "P0", "#fff", actor=actor)

        assert Tag.objects.filter(board_id=task.board_id).count() == 0

    def test_the_fiftieth_tag_is_the_last(self) -> None:
        task, agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        for number in range(MAX_TAGS_PER_BOARD):
            create_tag.execute(workspace_id, task.board_id, f"T{number}", "slate", actor=actor)
        event = agent_event(agent.id, "over")

        with pytest.raises(BoardTagLimit, match=r"^board_tag_limit$"):
            create_tag.execute(
                workspace_id, task.board_id, "overflow", "red", actor=actor, event=event
            )

        Tag.objects.filter(board_id=task.board_id, name="T0").delete()
        created = create_tag.execute(
            workspace_id, task.board_id, "overflow", "red", actor=actor, event=event
        )
        assert created.name == "overflow"
        assert Tag.objects.filter(board_id=task.board_id).count() == MAX_TAGS_PER_BOARD

    def test_a_person_is_recorded_and_an_agent_of_another_board_is_refused(self) -> None:
        task, _agent, _actor = task_with_agent()
        workspace_id = task.board.workspace_id
        person = a_person()

        created = create_tag.execute(workspace_id, task.board_id, "P0", "green", actor=person)

        assert Tag.objects.get(pk=created.id).created_by_person_id == person.id
        outsider = AgentFactory.create(board=another_board(workspace_id))
        with pytest.raises(ActingAgentOnAnotherBoard):
            create_tag.execute(
                workspace_id,
                task.board_id,
                "P1",
                "blue",
                actor=Actor.agent(outsider.id),
                event=agent_event(outsider.id, "nope"),
            )
        with pytest.raises(BoardNotFound):
            create_tag.execute(
                WorkspaceFactory.create().id, task.board_id, "P1", "blue", actor=person
            )

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.factories import AgentFactory
from apps.boards._column_helpers import check_deferred_constraints, layout, new_board
from apps.boards.domain.exceptions import (
    BoardNeedsAColumn,
    ColumnHasIntegrations,
    ColumnHasTasks,
    ColumnNotFound,
    InvalidTargetColumn,
)
from apps.boards.usecases import remove_column
from apps.integrations.usecases import create_integration, list_integrations
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task, list_tasks
from apps.workspaces.factories import WorkspaceFactory, a_person


def add_tasks(workspace_id: int, column_id: int, *titles: str) -> list[int]:
    return [
        create_task.execute(workspace_id, column_id, TaskData(title=t), actor=a_person()).id
        for t in titles
    ]


def tasks_by_column(workspace_id: int, board_id: int) -> list[tuple[str, int, int | None]]:
    return [(t.title, t.column_id, t.position) for t in list_tasks.execute(workspace_id, board_id)]


@pytest.mark.integration
@pytest.mark.django_db
class TestRemoveColumn:
    def test_removes_an_empty_column_and_closes_the_gap(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()

        removed = remove_column.execute(workspace_id, todo, actor=a_person())

        check_deferred_constraints()
        assert (removed.column_id, removed.target_column_id, removed.moved_task_ids) == (
            todo,
            None,
            (),
        )
        assert layout(workspace_id, board_id) == [("Doing", 0), ("Done", 1)]

    def test_moves_its_tasks_to_the_bottom_of_the_target_in_order(self) -> None:
        workspace_id, board_id, (_, doing, done) = new_board()
        add_tasks(workspace_id, done, "Shipped")
        moved = add_tasks(workspace_id, doing, "A", "B")

        removed = remove_column.execute(workspace_id, doing, done, actor=a_person())

        check_deferred_constraints()
        assert removed.moved_task_ids == tuple(moved)
        assert tasks_by_column(workspace_id, board_id) == [
            ("Shipped", done, 0),
            ("A", done, 1),
            ("B", done, 2),
        ]
        assert layout(workspace_id, board_id) == [("To do", 0), ("Done", 1)]

    def test_each_moved_task_gets_a_moved_entry_by_the_actor(self) -> None:
        workspace_id, _, (todo, doing, _) = new_board()
        (task_id,) = add_tasks(workspace_id, doing, "A")
        person = a_person()

        remove_column.execute(workspace_id, doing, todo, actor=person)

        assert timeline(task_id)[-1] == (
            "moved",
            person,
            "",
            {
                "from_column": {"id": doing, "name": "Doing"},
                "to_column": {"id": todo, "name": "To do"},
            },
        )

    def test_a_column_with_tasks_and_no_target_stays(self) -> None:
        workspace_id, board_id, (_, doing, _) = new_board()
        add_tasks(workspace_id, doing, "A")
        entries = activity_count()

        with pytest.raises(ColumnHasTasks):
            remove_column.execute(workspace_id, doing, actor=a_person())

        assert len(layout(workspace_id, board_id)) == 3
        assert activity_count() == entries

    def test_its_integrations_move_to_the_target(self) -> None:
        workspace_id, board_id, (todo, doing, _) = new_board()
        hook = create_integration.execute(
            workspace_id, todo, "Sentry", "generic_json", actor=a_person()
        )

        remove_column.execute(workspace_id, todo, doing, actor=a_person())

        assert list_integrations.execute(workspace_id, board_id, within=None)[0].column_id == doing
        assert hook.column_id == todo

    def test_a_column_integrations_send_tasks_to_stays_without_a_target(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()
        create_integration.execute(workspace_id, todo, "Sentry", "generic_json", actor=a_person())

        with pytest.raises(ColumnHasIntegrations):
            remove_column.execute(workspace_id, todo, actor=a_person())
        assert layout(workspace_id, board_id)[0] == ("To do", 0)

    def test_the_target_cannot_be_the_column_itself(self) -> None:
        workspace_id, _, (todo, _, _) = new_board()

        with pytest.raises(InvalidTargetColumn):
            remove_column.execute(workspace_id, todo, todo, actor=a_person())

    def test_the_target_must_be_on_the_same_board(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()
        _, _, (other, _, _) = new_board(workspace_id, name="Ops")

        with pytest.raises(ColumnNotFound):
            remove_column.execute(workspace_id, todo, other, actor=a_person())

        assert len(layout(workspace_id, board_id)) == 3

    def test_the_last_column_stays(self) -> None:
        workspace_id, board_id, (todo, doing, done) = new_board()
        remove_column.execute(workspace_id, todo, actor=a_person())
        remove_column.execute(workspace_id, doing, actor=a_person())

        with pytest.raises(BoardNeedsAColumn):
            remove_column.execute(workspace_id, done, actor=a_person())

        assert layout(workspace_id, board_id) == [("Done", 0)]

    def test_a_column_of_another_workspace_is_not_found(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()

        with pytest.raises(ColumnNotFound):
            remove_column.execute(WorkspaceFactory.create().id, todo, actor=a_person())

        assert len(layout(workspace_id, board_id)) == 3


@pytest.mark.integration
@pytest.mark.django_db
class TestRemoveColumnAsAnAgent:
    def test_replay_returns_the_first_result_and_changes_nothing_more(self) -> None:
        workspace_id, board_id, (_, doing, done) = new_board()
        (task_id,) = add_tasks(workspace_id, doing, "A")
        agent = AgentFactory.create(workspace_id=workspace_id)
        event = agent_event(agent.id, "evt-1")

        first = remove_column.execute(workspace_id, doing, done, event, actor=Actor.agent(agent.id))
        entries = activity_count()
        second = remove_column.execute(
            workspace_id, doing, done, event, actor=Actor.agent(agent.id)
        )

        assert second == first
        assert layout(workspace_id, board_id) == [("To do", 0), ("Done", 1)]
        assert activity_count() == entries
        assert [kind for kind, *_ in timeline(task_id)] == ["created", "moved"]

    def test_a_failed_call_does_not_use_up_the_event(self) -> None:
        workspace_id, _, (_, doing, done) = new_board()
        add_tasks(workspace_id, doing, "A")
        agent = AgentFactory.create(workspace_id=workspace_id)
        event = agent_event(agent.id, "evt-1")

        with pytest.raises(ColumnHasTasks):
            remove_column.execute(workspace_id, doing, None, event, actor=Actor.agent(agent.id))
        removed = remove_column.execute(
            workspace_id, doing, done, event, actor=Actor.agent(agent.id)
        )

        assert removed.target_column_id == done

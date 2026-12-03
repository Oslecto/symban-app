import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._column_helpers import layout, new_board
from apps.mcp.tools import remove_column
from apps.mcp.tools.base import ToolError
from apps.tasks._activity_helpers import timeline
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task
from apps.workspaces.factories import a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestRemoveColumn:
    def test_moves_the_tasks_and_removes_the_column_as_the_agent(self) -> None:
        workspace_id, board_id, (_, doing, done) = new_board()
        task = create_task.execute(workspace_id, doing, TaskData(title="A"), actor=a_person())
        agent = AgentFactory.create(workspace_id=workspace_id)

        result = remove_column.TOOL.handler(
            agent, {"column_id": doing, "target_column_id": done, "event_id": "evt-1"}
        )

        assert result == {
            "removed": {"column_id": doing, "target_column_id": done, "moved_task_ids": [task.id]}
        }
        assert layout(workspace_id, board_id) == [("To do", 0), ("Done", 1)]
        kind, actor, *_ = timeline(task.id)[-1]
        assert (kind, actor) == ("moved", Actor.agent(agent.id))

    def test_replay_with_the_same_event_id_returns_the_same_result(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()
        agent = AgentFactory.create(workspace_id=workspace_id)
        arguments = {"column_id": todo, "event_id": "evt-1"}

        first = remove_column.TOOL.handler(agent, arguments)
        second = remove_column.TOOL.handler(agent, arguments)

        assert second == first
        assert layout(workspace_id, board_id) == [("Doing", 0), ("Done", 1)]

    def test_a_column_with_tasks_and_no_target_is_a_tool_error(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()
        create_task.execute(workspace_id, todo, TaskData(title="A"), actor=a_person())

        with pytest.raises(ToolError, match=r"^This column has 1 task\(s\)"):
            remove_column.TOOL.handler(
                AgentFactory.create(workspace_id=workspace_id),
                {"column_id": todo, "event_id": "evt-1"},
            )

        assert len(layout(workspace_id, board_id)) == 3

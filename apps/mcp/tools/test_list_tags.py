import pytest

from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.list_tags import TOOL
from apps.tasks._tag_helpers import another_board, task_on, task_with_agent
from apps.tasks.usecases import add_tag, create_tag
from apps.workspaces.factories import WorkspaceFactory, a_person


def _caller(agent_id: int, name: str, workspace_id: int) -> FakeAgent:
    return FakeAgent(id=agent_id, name=name, workspace_id=workspace_id)


@pytest.mark.integration
@pytest.mark.django_db
class TestListTags:
    def test_returns_creation_order_and_hides_another_board(self) -> None:
        task, agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        other = task_on(task.board)
        p0 = create_tag.execute(workspace_id, task.board_id, "P0", "red", actor=actor)
        p1 = create_tag.execute(workspace_id, task.board_id, "P1", "amber", actor=actor)
        add_tag.execute(workspace_id, task.id, p0.id, actor=actor)
        add_tag.execute(workspace_id, other.id, p0.id, actor=actor)
        elsewhere = another_board(workspace_id)
        create_tag.execute(workspace_id, elsewhere.id, "Q4", "teal", actor=a_person())
        caller = _caller(agent.id, agent.name, workspace_id)

        listed = TOOL.handler(caller, {"board_id": task.board_id})
        other_board = TOOL.handler(caller, {"board_id": elsewhere.id})

        assert listed == {
            "tags": [
                {"id": p0.id, "name": "P0", "color": "red", "task_count": 2},
                {"id": p1.id, "name": "P1", "color": "amber", "task_count": 0},
            ]
        }
        assert [tag["name"] for tag in other_board["tags"]] == ["Q4"]

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        task, agent, _actor = task_with_agent()

        with pytest.raises(ToolError, match=r"^Board .+ not found"):
            TOOL.handler(
                _caller(agent.id, agent.name, WorkspaceFactory.create().id),
                {"board_id": task.board_id},
            )

    def test_requires_a_board(self) -> None:
        with pytest.raises(InvalidArguments, match="'board_id' is required"):
            validate_arguments(TOOL.input_schema, {})

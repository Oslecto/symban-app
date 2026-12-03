import pytest

from apps.agents.factories import AgentFactory
from apps.boards._column_helpers import layout, new_board
from apps.mcp.tools import add_column
from apps.mcp.tools.base import ToolError
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestAddColumn:
    def test_adds_the_column_at_the_right_end(self) -> None:
        workspace_id, board_id, _ = new_board()
        agent = AgentFactory.create(workspace_id=workspace_id)

        result = add_column.TOOL.handler(
            agent, {"board_id": board_id, "name": "QA", "event_id": "evt-1"}
        )

        assert result["column"] | {"id": 0} == {
            "id": 0,
            "name": "QA",
            "position": 3,
            "is_trigger": False,
        }
        assert layout(workspace_id, board_id)[-1] == ("QA", 3)

    def test_replay_with_the_same_event_id_returns_the_same_column(self) -> None:
        workspace_id, board_id, _ = new_board()
        agent = AgentFactory.create(workspace_id=workspace_id)
        arguments = {"board_id": board_id, "name": "QA", "event_id": "evt-1"}

        first = add_column.TOOL.handler(agent, arguments)
        second = add_column.TOOL.handler(agent, arguments)

        assert second == first
        assert len(layout(workspace_id, board_id)) == 4

    def test_a_board_of_another_workspace_is_a_tool_error(self) -> None:
        _, board_id, _ = new_board()
        stranger = AgentFactory.create(workspace=WorkspaceFactory.create())

        with pytest.raises(ToolError, match=f"Board {board_id} not found"):
            add_column.TOOL.handler(
                stranger, {"board_id": board_id, "name": "QA", "event_id": "evt-1"}
            )

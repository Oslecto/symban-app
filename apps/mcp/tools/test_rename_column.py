import pytest

from apps.agents.factories import AgentFactory
from apps.boards._column_helpers import layout, new_board
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools import rename_column
from apps.mcp.tools.base import ToolError
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestRenameColumn:
    def test_renames_and_replays_to_the_same_state(self) -> None:
        workspace_id, board_id, (_, doing, _) = new_board()
        agent = AgentFactory.create(board_id=board_id)

        results = [
            rename_column.TOOL.handler(agent, {"column_id": doing, "name": "In progress"})
            for _ in range(2)
        ]

        assert (
            results[0]
            == results[1]
            == {"column": {"id": doing, "name": "In progress", "position": 1, "is_trigger": False}}
        )
        assert layout(workspace_id, board_id)[1] == ("In progress", 1)

    def test_a_blank_name_is_a_tool_error(self) -> None:
        workspace_id, _, (todo, _, _) = new_board()

        with pytest.raises(ToolError, match=r"^Column name is required\.$"):
            rename_column.TOOL.handler(
                FakeAgent(workspace_id=workspace_id), {"column_id": todo, "name": "  "}
            )

    def test_a_column_of_another_workspace_is_a_tool_error(self) -> None:
        _, _, (todo, _, _) = new_board()

        with pytest.raises(ToolError, match=r"^Column not found\.$"):
            rename_column.TOOL.handler(
                FakeAgent(workspace_id=WorkspaceFactory.create().id),
                {"column_id": todo, "name": "Mine"},
            )

import pytest

from apps.agents.factories import AgentFactory
from apps.boards.factories import ColumnFactory
from apps.boards.usecases import list_columns
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools import set_column_trigger
from apps.mcp.tools.base import ToolError
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestSetColumnTrigger:
    def test_marks_a_column_of_the_callers_workspace(self) -> None:
        column = ColumnFactory.create()
        workspace_id = column.board.workspace_id

        result = set_column_trigger.TOOL.handler(
            AgentFactory.create(board=column.board), {"column_id": column.id, "is_trigger": True}
        )

        assert result == {"column": {"id": column.id, "name": column.name, "is_trigger": True}}
        (stored,) = list_columns.execute(workspace_id, column.board_id)
        assert stored.is_trigger is True

    def test_replay_lands_in_the_same_state(self) -> None:
        column = ColumnFactory.create()
        agent = AgentFactory.create(board=column.board)

        for _ in range(2):
            set_column_trigger.TOOL.handler(agent, {"column_id": column.id, "is_trigger": True})

        (stored,) = list_columns.execute(column.board.workspace_id, column.board_id)
        assert stored.is_trigger is True

    def test_a_column_of_another_workspace_is_a_tool_error(self) -> None:
        column = ColumnFactory.create()

        with pytest.raises(ToolError, match="Column not found"):
            set_column_trigger.TOOL.handler(
                FakeAgent(workspace_id=WorkspaceFactory.create().id),
                {"column_id": column.id, "is_trigger": True},
            )

import pytest

from apps.agents.factories import AgentFactory
from apps.boards._column_helpers import layout, new_board
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import reorder_columns
from apps.mcp.tools.base import ToolError


@pytest.mark.integration
@pytest.mark.django_db
class TestReorderColumns:
    def test_reorders_and_replays_to_the_same_order(self) -> None:
        workspace_id, board_id, (todo, doing, done) = new_board()
        agent = AgentFactory.create(board_id=board_id)
        arguments = {"board_id": board_id, "column_ids": [done, todo, doing]}

        results = [reorder_columns.TOOL.handler(agent, arguments) for _ in range(2)]

        assert results[0] == results[1]
        assert [(c["id"], c["position"]) for c in results[0]["columns"]] == [
            (done, 0),
            (todo, 1),
            (doing, 2),
        ]
        assert layout(workspace_id, board_id) == [("Done", 0), ("To do", 1), ("Doing", 2)]

    def test_a_partial_order_is_a_tool_error(self) -> None:
        _, board_id, (todo, doing, _) = new_board()

        with pytest.raises(ToolError, match="exactly once"):
            reorder_columns.TOOL.handler(
                AgentFactory.create(board_id=board_id),
                {"board_id": board_id, "column_ids": [doing, todo]},
            )


@pytest.mark.unit
class TestReorderColumnsSchema:
    def test_column_ids_are_integers(self) -> None:
        with pytest.raises(InvalidArguments, match=r"'column_ids\[0\]' must be an integer"):
            validate_arguments(
                reorder_columns.TOOL.input_schema,
                {"board_id": 1, "column_ids": ["2"], "as_agent": 1},
            )

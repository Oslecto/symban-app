from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import add_comment, get_board_version, list_changes
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks.domain.changes import MAX_CHANGE_TEXT
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestListChanges:
    def test_lists_the_comments_after_the_cursor_with_their_task_and_the_text_cut(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        agent = AgentFactory.create(board=board)
        column = list_columns.execute(agent.workspace_id, board.id)[0]
        task = create_task.execute(
            agent.workspace_id,
            column.id,
            TaskData(title="Call", description="Secret plan"),
            actor=a_person(),
        )
        since = get_board_version.TOOL.handler(agent, {"board_id": board.id})["cursor"]
        long = "x" * (MAX_CHANGE_TEXT + 20)
        comment = add_comment.TOOL.handler(
            agent, {"task_id": task.id, "text": long, "event_id": "c1"}
        )["activity"]

        with mock.patch(
            "apps.tasks.usecases.list_changes.now",
            return_value=timezone.now() + timedelta(minutes=1),
        ):
            result = list_changes.TOOL.handler(agent, {"board_id": board.id, "since": since})

        assert result == {
            "board": {"id": board.id, "name": "Sales"},
            "changes": [
                {
                    "id": comment["id"],
                    "kind": "comment",
                    "task": {
                        "id": task.id,
                        "key": "S1",
                        "title": "Call",
                        "column": {"id": column.id, "name": column.name},
                        "archived": False,
                    },
                    "actor": comment["actor"],
                    "text": "x" * MAX_CHANGE_TEXT,
                    "text_truncated": True,
                    "payload": comment["payload"],
                    "created_at": comment["created_at"],
                }
            ],
            "cursor": comment["id"],
            "has_more": False,
        }
        assert "Secret plan" not in repr(result)

    def test_a_board_of_another_workspace_is_a_tool_error(self) -> None:
        agent = AgentFactory.create()
        board = create_board.execute(agent.workspace_id, BoardData(name="Sales"))

        with pytest.raises(ToolError, match=rf"^Board {board.id} not found in this workspace\.$"):
            list_changes.TOOL.handler(
                FakeAgent(workspace_id=agent.workspace_id + 1), {"board_id": board.id, "since": 0}
            )

    def test_is_registered(self) -> None:
        assert TOOLS["list_changes"] is list_changes.TOOL


@pytest.mark.unit
class TestListChangesSchema:
    @pytest.mark.parametrize("missing", ["board_id", "since"])
    def test_board_id_and_since_are_required(self, missing: str) -> None:
        arguments = {"board_id": 1, "since": 0}
        del arguments[missing]

        with pytest.raises(InvalidArguments, match=f"'{missing}' is required"):
            validate_arguments(list_changes.TOOL.input_schema, arguments)

    @pytest.mark.parametrize(
        "arguments", [{"since": -1}, {"since": 0, "limit": 0}, {"since": 0, "limit": 201}]
    )
    def test_since_and_limit_out_of_range_are_refused(self, arguments: dict[str, int]) -> None:
        with pytest.raises(InvalidArguments):
            validate_arguments(list_changes.TOOL.input_schema, {"board_id": 1, **arguments})

    def test_takes_limits_from_1_to_200(self) -> None:
        for limit in (1, 200):
            validate_arguments(
                list_changes.TOOL.input_schema, {"board_id": 1, "since": 0, "limit": limit}
            )

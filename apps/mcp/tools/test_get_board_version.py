import pytest
from django.core.cache import caches
from django.test import Client, override_settings

from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import add_comment, get_board_version
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestGetBoardVersion:
    def test_an_agents_comment_moves_the_version_and_counts_after_the_cursor(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        agent = AgentFactory.create(board=board)
        column = list_columns.execute(agent.workspace_id, board.id)[0]
        task = create_task.execute(
            agent.workspace_id, column.id, TaskData(title="Call"), actor=a_person()
        )
        before = get_board_version.TOOL.handler(agent, {"board_id": board.id})

        comment = add_comment.TOOL.handler(
            agent, {"task_id": task.id, "text": "On it", "event_id": "c1"}
        )
        after = get_board_version.TOOL.handler(
            agent, {"board_id": board.id, "since": before["cursor"]}
        )

        assert after["version"] != before["version"]
        assert (after["cursor"], after["changes"]) == (comment["activity"]["id"], 1)
        assert sorted(after) == ["attention_version", "changes", "cursor", "version", "watch_url"]

    @override_settings(PUBLIC_BASE_URL="https://symban.example")
    def test_watch_url_is_the_boards_public_version_url(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        agent = AgentFactory.create(board=board)
        caches["ratelimit"].clear()

        result = get_board_version.TOOL.handler(agent, {"board_id": board.id})

        prefix = f"https://symban.example/b/{board.id}/version/"
        assert result["watch_url"].startswith(prefix)
        assert len(result["watch_url"]) == len(prefix) + 43
        served = Client().get(result["watch_url"].removeprefix("https://symban.example"))
        assert served.json() == {
            "version": result["version"],
            "attention_version": result["attention_version"],
        }

    def test_idempotent_watch_url_is_the_same_on_every_call(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        agent = AgentFactory.create(board=board)

        first = get_board_version.TOOL.handler(agent, {"board_id": board.id})["watch_url"]

        assert get_board_version.TOOL.handler(agent, {"board_id": board.id})["watch_url"] == first

    def test_a_board_of_another_workspace_is_a_tool_error(self) -> None:
        agent = AgentFactory.create()
        board = create_board.execute(agent.workspace_id, BoardData(name="Sales"))

        with pytest.raises(ToolError, match=rf"^Board {board.id} not found in this workspace\.$"):
            get_board_version.TOOL.handler(
                FakeAgent(workspace_id=agent.workspace_id + 1), {"board_id": board.id}
            )

    def test_is_registered(self) -> None:
        assert TOOLS["get_board_version"] is get_board_version.TOOL


@pytest.mark.unit
class TestGetBoardVersionSchema:
    def test_board_id_is_required(self) -> None:
        with pytest.raises(InvalidArguments, match="'board_id' is required"):
            validate_arguments(get_board_version.TOOL.input_schema, {})

    def test_since_cannot_be_negative(self) -> None:
        with pytest.raises(InvalidArguments, match="'since'"):
            validate_arguments(get_board_version.TOOL.input_schema, {"board_id": 1, "since": -1})

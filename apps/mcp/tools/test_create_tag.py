import pytest

from apps.agents.factories import AgentFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.create_tag import TOOL
from apps.mcp.tools.list_tags import TOOL as LIST
from apps.tasks._tag_helpers import another_board, task_with_agent
from apps.tasks.domain.tags import MAX_TAGS_PER_BOARD


def _caller(agent_id: int, name: str, workspace_id: int) -> FakeAgent:
    return FakeAgent(id=agent_id, name=name, workspace_id=workspace_id)


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateTag:
    def test_creates_a_tag_and_a_replay_returns_it(self) -> None:
        task, agent, _actor = task_with_agent()
        caller = _caller(agent.id, agent.name, task.board.workspace_id)
        arguments = {
            "board_id": task.board_id,
            "name": "  P0   high ",
            "color": " Violet ",
            "event_id": "t1",
        }

        first = TOOL.handler(caller, arguments)
        second = TOOL.handler(caller, {**arguments, "name": "Other", "color": "red"})

        assert first == {"tag": {"id": first["tag"]["id"], "name": "P0 high", "color": "violet"}}
        assert second == first
        assert LIST.handler(caller, {"board_id": task.board_id})["tags"] == [
            {**first["tag"], "task_count": 0}
        ]

    @pytest.mark.parametrize(
        ("name", "color", "error"),
        [
            ("", "red", "empty_name"),
            ("   ", "red", "empty_name"),
            ("a" * 33, "red", "name_too_long"),
            ("P0", "purple", "invalid_color"),
            ("P0", "#7c3aed", "invalid_color"),
        ],
    )
    def test_rejects_a_bad_name_or_colour(self, name: str, color: str, error: str) -> None:
        task, agent, _actor = task_with_agent()
        caller = _caller(agent.id, agent.name, task.board.workspace_id)

        with pytest.raises(ToolError, match=rf"^{error}$"):
            TOOL.handler(
                caller,
                {"board_id": task.board_id, "name": name, "color": color, "event_id": "bad"},
            )

        assert LIST.handler(caller, {"board_id": task.board_id})["tags"] == []

    def test_a_duplicate_name_ignoring_case_is_rejected(self) -> None:
        task, agent, _actor = task_with_agent()
        caller = _caller(agent.id, agent.name, task.board.workspace_id)
        TOOL.handler(
            caller, {"board_id": task.board_id, "name": "P0", "color": "red", "event_id": "a"}
        )

        with pytest.raises(ToolError, match=r"^duplicate_name$"):
            TOOL.handler(
                caller,
                {"board_id": task.board_id, "name": " p0 ", "color": "blue", "event_id": "b"},
            )

    def test_the_board_cap_is_board_tag_limit(self) -> None:
        task, agent, _actor = task_with_agent()
        caller = _caller(agent.id, agent.name, task.board.workspace_id)
        for number in range(MAX_TAGS_PER_BOARD):
            TOOL.handler(
                caller,
                {
                    "board_id": task.board_id,
                    "name": f"T{number}",
                    "color": "slate",
                    "event_id": f"n{number}",
                },
            )

        with pytest.raises(ToolError, match=r"^board_tag_limit$"):
            TOOL.handler(
                caller,
                {"board_id": task.board_id, "name": "overflow", "color": "red", "event_id": "over"},
            )

    def test_an_agent_of_another_board_cannot_create(self) -> None:
        task, _agent, _actor = task_with_agent()
        outsider = AgentFactory.create(board=another_board(task.board.workspace_id))
        caller = _caller(outsider.id, outsider.name, task.board.workspace_id)

        with pytest.raises(ToolError, match="not to board_id"):
            TOOL.handler(
                caller, {"board_id": task.board_id, "name": "P0", "color": "red", "event_id": "x"}
            )

    def test_requires_its_arguments(self) -> None:
        with pytest.raises(InvalidArguments, match="'color' is required"):
            validate_arguments(TOOL.input_schema, {"board_id": 1, "name": "P0", "event_id": "e"})

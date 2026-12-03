import pytest

from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.create_tag import TOOL as CREATE
from apps.mcp.tools.update_tag import TOOL
from apps.tasks._tag_helpers import task_with_agent


def _caller(agent_id: int, name: str, workspace_id: int) -> FakeAgent:
    return FakeAgent(id=agent_id, name=name, workspace_id=workspace_id)


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateTag:
    def test_replay_returns_the_first_tag(self) -> None:
        task, agent, _actor = task_with_agent()
        caller = _caller(agent.id, agent.name, task.board.workspace_id)
        created = CREATE.handler(
            caller, {"board_id": task.board_id, "name": "P0", "color": "red", "event_id": "c"}
        )
        arguments = {"tag_id": created["tag"]["id"], "name": "P1", "event_id": "u"}

        first = TOOL.handler(caller, arguments)
        second = TOOL.handler(caller, {**arguments, "name": "P2", "color": "green"})

        assert first == {"tag": {"id": created["tag"]["id"], "name": "P1", "color": "red"}}
        assert second == first

    def test_nothing_to_change_is_a_tool_error_that_leaves_the_event_id_unused(self) -> None:
        task, agent, _actor = task_with_agent()
        caller = _caller(agent.id, agent.name, task.board.workspace_id)
        created = CREATE.handler(
            caller, {"board_id": task.board_id, "name": "P0", "color": "red", "event_id": "c"}
        )

        with pytest.raises(ToolError, match=r"^Give a name, a color or both\.$"):
            TOOL.handler(caller, {"tag_id": created["tag"]["id"], "event_id": "u"})

        updated = TOOL.handler(
            caller, {"tag_id": created["tag"]["id"], "color": "blue", "event_id": "u"}
        )
        assert updated["tag"]["color"] == "blue"

    def test_a_missing_tag_is_not_found(self) -> None:
        task, agent, _actor = task_with_agent()
        caller = _caller(agent.id, agent.name, task.board.workspace_id)

        with pytest.raises(ToolError, match=r"^Tag not found\.$"):
            TOOL.handler(caller, {"tag_id": 1, "name": "P0", "event_id": "u"})

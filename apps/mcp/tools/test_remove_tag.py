import pytest

from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools.add_tag import TOOL as ADD
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.create_tag import TOOL as CREATE
from apps.mcp.tools.remove_tag import TOOL
from apps.tasks._tag_helpers import another_board, task_with_agent
from apps.tasks.usecases import create_tag
from apps.workspaces.factories import a_person


def _caller(agent_id: int, name: str, workspace_id: int) -> FakeAgent:
    return FakeAgent(id=agent_id, name=name, workspace_id=workspace_id)


@pytest.mark.integration
@pytest.mark.django_db
class TestRemoveTag:
    def test_is_idempotent(self) -> None:
        task, agent, _actor = task_with_agent()
        caller = _caller(agent.id, agent.name, task.board.workspace_id)
        created = CREATE.handler(
            caller, {"board_id": task.board_id, "name": "P0", "color": "red", "event_id": "c"}
        )["tag"]
        kept = CREATE.handler(
            caller, {"board_id": task.board_id, "name": "P1", "color": "blue", "event_id": "k"}
        )["tag"]
        ADD.handler(caller, {"task_id": task.id, "tag_id": created["id"]})
        ADD.handler(caller, {"task_id": task.id, "tag_id": kept["id"]})

        first = TOOL.handler(caller, {"task_id": task.id, "tag_id": created["id"]})
        second = TOOL.handler(caller, {"task_id": task.id, "tag_id": created["id"]})

        assert first == {"tags": [kept]}
        assert second == first

    def test_a_tag_from_another_board_is_rejected(self) -> None:
        task, agent, _actor = task_with_agent()
        foreign = create_tag.execute(
            task.board.workspace_id,
            another_board(task.board.workspace_id).id,
            "Q4",
            "teal",
            actor=a_person(),
        )

        with pytest.raises(ToolError, match=r"^tag_not_on_board$"):
            TOOL.handler(
                _caller(agent.id, agent.name, task.board.workspace_id),
                {"task_id": task.id, "tag_id": foreign.id},
            )

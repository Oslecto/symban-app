import pytest

from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.create_tag import TOOL as CREATE
from apps.mcp.tools.delete_tag import TOOL
from apps.mcp.tools.get_task import TOOL as GET
from apps.mcp.tools.list_tags import TOOL as LIST
from apps.tasks._tag_helpers import task_with_agent
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import add_tag


def _caller(agent_id: int, name: str, workspace_id: int) -> FakeAgent:
    return FakeAgent(id=agent_id, name=name, workspace_id=workspace_id)


@pytest.mark.integration
@pytest.mark.django_db
class TestDeleteTag:
    def test_removes_the_tag_from_every_task_and_a_replay_reports_the_same_count(self) -> None:
        task, agent, actor = task_with_agent()
        caller = _caller(agent.id, agent.name, task.board.workspace_id)
        other = TaskFactory.create(column=task.column, board=task.board)
        created = CREATE.handler(
            caller, {"board_id": task.board_id, "name": "P0", "color": "red", "event_id": "c"}
        )
        tag_id = created["tag"]["id"]
        add_tag.execute(task.board.workspace_id, task.id, tag_id, actor=actor)
        add_tag.execute(task.board.workspace_id, other.id, tag_id, actor=actor)
        arguments = {"tag_id": tag_id, "event_id": "d"}

        first = TOOL.handler(caller, arguments)
        second = TOOL.handler(caller, arguments)

        assert first == {"deleted": True, "removed_from_tasks": 2}
        assert second == first
        assert LIST.handler(caller, {"board_id": task.board_id})["tags"] == []
        assert GET.handler(caller, {"task_id": task.id})["task"]["tags"] == []

    def test_a_missing_tag_is_not_found(self) -> None:
        task, agent, _actor = task_with_agent()

        with pytest.raises(ToolError, match=r"^Tag not found\.$"):
            TOOL.handler(
                _caller(agent.id, agent.name, task.board.workspace_id),
                {"tag_id": 1, "event_id": "d"},
            )

import pytest

from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools.add_tag import TOOL
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.create_tag import TOOL as CREATE
from apps.mcp.tools.get_task import TOOL as GET
from apps.tasks._tag_helpers import another_board, task_with_agent
from apps.tasks.domain.tags import MAX_TAGS_PER_TASK
from apps.tasks.usecases import create_tag
from apps.workspaces.factories import a_person


def _caller(agent_id: int, name: str, workspace_id: int) -> FakeAgent:
    return FakeAgent(id=agent_id, name=name, workspace_id=workspace_id)


@pytest.mark.integration
@pytest.mark.django_db
class TestAddTag:
    def test_idempotent_add_and_board_order_on_the_task(self) -> None:
        task, agent, _actor = task_with_agent()
        caller = _caller(agent.id, agent.name, task.board.workspace_id)
        first = CREATE.handler(
            caller, {"board_id": task.board_id, "name": "P0", "color": "red", "event_id": "a"}
        )["tag"]
        second = CREATE.handler(
            caller,
            {"board_id": task.board_id, "name": "Blocked", "color": "slate", "event_id": "b"},
        )["tag"]

        attached = TOOL.handler(caller, {"task_id": task.id, "tag_id": second["id"]})
        again = TOOL.handler(caller, {"task_id": task.id, "tag_id": second["id"]})
        both = TOOL.handler(caller, {"task_id": task.id, "tag_id": first["id"]})

        assert again == attached == {"tags": [second]}
        assert both == {"tags": [first, second]}
        assert GET.handler(caller, {"task_id": task.id})["task"]["tags"] == [first, second]

    def test_rejects_another_boards_tag(self) -> None:
        task, agent, _actor = task_with_agent()
        workspace_id = task.board.workspace_id
        person_board = another_board(workspace_id)
        foreign = create_tag.execute(workspace_id, person_board.id, "Q4", "teal", actor=a_person())
        caller = _caller(agent.id, agent.name, workspace_id)

        with pytest.raises(ToolError, match=r"^tag_not_on_board$"):
            TOOL.handler(caller, {"task_id": task.id, "tag_id": foreign.id})

        assert GET.handler(caller, {"task_id": task.id})["task"]["tags"] == []

    def test_the_task_cap_is_task_tag_limit(self) -> None:
        task, agent, _actor = task_with_agent()
        caller = _caller(agent.id, agent.name, task.board.workspace_id)
        for number in range(MAX_TAGS_PER_TASK):
            created = CREATE.handler(
                caller,
                {
                    "board_id": task.board_id,
                    "name": f"T{number}",
                    "color": "violet",
                    "event_id": f"c{number}",
                },
            )
            TOOL.handler(caller, {"task_id": task.id, "tag_id": created["tag"]["id"]})
        extra = CREATE.handler(
            caller, {"board_id": task.board_id, "name": "extra", "color": "pink", "event_id": "x"}
        )

        with pytest.raises(ToolError, match=r"^task_tag_limit$"):
            TOOL.handler(caller, {"task_id": task.id, "tag_id": extra["tag"]["id"]})

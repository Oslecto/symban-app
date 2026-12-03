from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.list_activity import TOOL
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import add_comment
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

if TYPE_CHECKING:
    from apps.tasks.models import Task


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


@pytest.mark.integration
@pytest.mark.django_db
class TestListActivity:
    def test_returns_the_timeline_oldest_first(self, task: "Task") -> None:
        workspace_id = task.column.board.workspace_id
        ana = MembershipFactory.create(workspace_id=workspace_id, user__first_name="Ana").user
        coder = AgentFactory.create(workspace_id=workspace_id, name="Coder")
        add_comment.execute(workspace_id, task.id, "Please start", actor=Actor.person(ana.pk))
        add_comment.execute(workspace_id, task.id, "On it", actor=Actor.agent(coder.id))

        result = TOOL.handler(FakeAgent(workspace_id=workspace_id), {"task_id": task.id})

        assert [(e["kind"], e["actor"], e["text"]) for e in result["activity"]] == [
            ("comment", {"kind": "person", "id": ana.pk, "name": "Ana"}, "Please start"),
            ("comment", {"kind": "agent", "id": coder.id, "name": "Coder"}, "On it"),
        ]
        assert set(result["activity"][0]) == {
            "id",
            "kind",
            "actor",
            "text",
            "payload",
            "created_at",
        }

    def test_limit_keeps_the_newest(self, task: "Task") -> None:
        workspace_id = task.column.board.workspace_id
        ana = Actor.person(MembershipFactory.create(workspace_id=workspace_id).user_id)
        for text in ("one", "two", "three"):
            add_comment.execute(workspace_id, task.id, text, actor=ana)

        result = TOOL.handler(
            FakeAgent(workspace_id=workspace_id), {"task_id": task.id, "limit": 1}
        )

        assert [entry["text"] for entry in result["activity"]] == ["three"]

    def test_a_task_of_another_workspace_is_not_found(self, task: "Task") -> None:
        outsider = FakeAgent(workspace_id=WorkspaceFactory.create().id)

        with pytest.raises(ToolError, match=r"^Task not found\.$"):
            TOOL.handler(outsider, {"task_id": task.id})

    def test_rejects_a_limit_below_one(self) -> None:
        with pytest.raises(InvalidArguments, match=r"^'limit' must be at least 1\.$"):
            validate_arguments(TOOL.input_schema, {"task_id": 1, "limit": 0})

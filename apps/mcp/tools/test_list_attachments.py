import pytest

from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.list_attachments import TOOL
from apps.tasks._attachment_helpers import attach, workspace_of
from apps.tasks.factories import TaskFactory
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestListAttachments:
    def test_lists_the_tasks_attachments(self) -> None:
        task = TaskFactory.create()
        first = attach(task, "a.png")
        second = attach(task, "b.txt", b"hi")

        result = TOOL.handler(FakeAgent(workspace_id=workspace_of(task)), {"task_id": task.id})

        assert [(a["id"], a["size"], a["markdown"]) for a in result["attachments"]] == [
            (str(first.id), first.size, f"![a.png](/files/{first.id}/a.png)"),
            (str(second.id), 2, f"[b.txt](/files/{second.id}/b.txt)"),
        ]

    def test_a_task_of_another_workspace_is_not_found(self) -> None:
        task = TaskFactory.create()

        with pytest.raises(ToolError, match=r"^Task not found\.$"):
            TOOL.handler(FakeAgent(workspace_id=WorkspaceFactory.create().id), {"task_id": task.id})

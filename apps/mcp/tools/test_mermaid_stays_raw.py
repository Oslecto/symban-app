"""K356: a ```mermaid fence is drawn only in the browser. Agents read the
text they or a person wrote, as written: no class, no HTML, no SVG."""

import base64

import pytest

from apps.agents.domain.actors import Actor
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools import get_attachment, get_task, list_activity
from apps.tasks._attachment_helpers import attach, workspace_of
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import add_comment
from apps.workspaces.factories import MembershipFactory

DIAGRAM = "Plan:\n\n```mermaid\ngraph TD\n  A[<b>Start</b>] --> B\n```"


@pytest.mark.integration
@pytest.mark.django_db
class TestMermaidStaysRawMarkdown:
    def test_get_task_returns_the_description_as_written(self) -> None:
        task = TaskFactory.create(description=DIAGRAM)

        result = get_task.TOOL.handler(
            FakeAgent(workspace_id=workspace_of(task)), {"task_id": task.pk}
        )

        assert result["task"]["description"] == DIAGRAM

    def test_list_activity_returns_the_comment_as_written(self) -> None:
        task = TaskFactory.create()
        workspace_id = workspace_of(task)
        ana = MembershipFactory.create(workspace_id=workspace_id).user
        add_comment.execute(workspace_id, task.pk, DIAGRAM, actor=Actor.person(ana.pk))

        result = list_activity.TOOL.handler(
            FakeAgent(workspace_id=workspace_id), {"task_id": task.pk}
        )

        assert [e["text"] for e in result["activity"] if e["kind"] == "comment"] == [DIAGRAM]

    def test_get_attachment_returns_the_md_file_unchanged(self) -> None:
        task = TaskFactory.create()
        stored = attach(task, "plan.md", DIAGRAM.encode())

        result = get_attachment.TOOL.handler(
            FakeAgent(workspace_id=workspace_of(task)), {"attachment_id": str(stored.id)}
        )

        assert base64.b64decode(result["attachment"]["content_base64"]) == DIAGRAM.encode()

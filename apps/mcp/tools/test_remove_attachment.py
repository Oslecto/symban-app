from typing import TYPE_CHECKING

import pytest

from apps.agents.factories import AgentFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.remove_attachment import TOOL
from apps.tasks._activity_helpers import timeline
from apps.tasks._attachment_helpers import attach, workspace_of
from apps.tasks.domain.exceptions import AttachmentNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import read_attachment_chunk

if TYPE_CHECKING:
    from apps.tasks.models import Task


def _caller(task: "Task") -> FakeAgent:
    agent = AgentFactory.create(workspace_id=workspace_of(task), board=task.column.board)
    return FakeAgent(id=agent.id, name=agent.name, workspace_id=workspace_of(task))


@pytest.mark.integration
@pytest.mark.django_db
class TestRemoveAttachment:
    def test_removes_it_as_the_calling_agent(self) -> None:
        task = TaskFactory.create()
        stored = attach(task, "a.png")

        result = TOOL.handler(_caller(task), {"attachment_id": str(stored.id), "event_id": "r1"})

        assert result["attachment"]["id"] == str(stored.id)
        with pytest.raises(AttachmentNotFound):
            read_attachment_chunk.execute(workspace_of(task), stored.id, offset=0, length=1)
        assert [kind for kind, *_ in timeline(task.id)] == ["attached", "attachment_removed"]

    def test_replay_with_the_same_event_id_removes_once(self) -> None:
        task = TaskFactory.create()
        stored = attach(task)
        caller = _caller(task)
        arguments = {"attachment_id": str(stored.id), "event_id": "r1"}

        first = TOOL.handler(caller, arguments)
        second = TOOL.handler(caller, arguments)

        assert second == first
        assert [kind for kind, *_ in timeline(task.id)] == ["attached", "attachment_removed"]

    def test_a_malformed_id_is_not_found(self) -> None:
        task = TaskFactory.create()

        with pytest.raises(ToolError, match=r"^Attachment not found\.$"):
            TOOL.handler(_caller(task), {"attachment_id": "nope", "event_id": "r1"})

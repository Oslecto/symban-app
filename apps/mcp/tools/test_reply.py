import pytest

from apps.agents.factories import AgentFactory
from apps.mcp._mcp_helpers import FakeAgent, FakeDomainError
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import reply, request_approval
from apps.mcp.tools._approval_test_helpers import FakeAnswer
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks.factories import TaskFactory


@pytest.mark.unit
class TestReply:
    def test_replies_as_the_calling_agent_in_its_workspace(self) -> None:
        use_case = FakeAnswer("replied")
        tool = reply.build(use_case, (FakeDomainError,))

        result = tool.handler(FakeAgent(id=12, workspace_id=3), {"request_id": 4, "text": "No"})

        assert use_case.calls == [(12, 3, 4, "No")]
        assert (result["approval_request"]["state"], result["approval_request"]["answer"]) == (
            "replied",
            "No",
        )
        assert result["approval_request"]["task_key"] == "K10"

    def test_idempotent_retry_returns_the_same_answer(self) -> None:
        tool = reply.build(FakeAnswer("replied"), (FakeDomainError,))

        first = tool.handler(FakeAgent(), {"request_id": 4, "text": "No"})
        second = tool.handler(FakeAgent(), {"request_id": 4, "text": "No"})

        assert second == first

    @pytest.mark.parametrize("missing", ["request_id", "text"])
    def test_requires(self, missing: str) -> None:
        arguments: dict[str, object] = {"request_id": 4, "text": "No"}
        del arguments[missing]

        with pytest.raises(InvalidArguments, match=f"'{missing}' is required"):
            validate_arguments(reply.TOOL.input_schema, arguments)


@pytest.mark.integration
@pytest.mark.django_db
class TestReplyOnTheRealUseCase:
    def test_a_superseded_request_is_a_non_transient_tool_error(self) -> None:
        task = TaskFactory.create()
        sdr = AgentFactory.create(workspace=task.column.board.workspace, name="SDR")
        old = request_approval.TOOL.handler(
            sdr, {"task_id": task.pk, "question": "Old?", "event_id": "e1"}
        )["approval_request"]
        request_approval.TOOL.handler(
            sdr, {"task_id": task.pk, "question": "New?", "event_id": "e2"}
        )
        reviewer = AgentFactory.create(workspace_id=sdr.workspace_id, name="Reviewer")

        with pytest.raises(ToolError, match=r"^This request was superseded"):
            reply.TOOL.handler(reviewer, {"request_id": old["id"], "text": "No"})

    def test_returns_the_key_of_the_task(self) -> None:
        task = TaskFactory.create(key="K187")
        sdr = AgentFactory.create(workspace=task.column.board.workspace, name="SDR")
        asked = request_approval.TOOL.handler(
            sdr, {"task_id": task.pk, "question": "Go?", "event_id": "e1"}
        )["approval_request"]
        reviewer = AgentFactory.create(workspace_id=sdr.workspace_id, name="Reviewer")

        result = reply.TOOL.handler(reviewer, {"request_id": asked["id"], "text": "No"})

        assert result["approval_request"]["task_key"] == "K187"

    def test_a_blank_reply_is_a_tool_error(self) -> None:
        task = TaskFactory.create()
        sdr = AgentFactory.create(workspace=task.column.board.workspace, name="SDR")
        asked = request_approval.TOOL.handler(
            sdr, {"task_id": task.pk, "question": "Go?", "event_id": "e1"}
        )["approval_request"]
        reviewer = AgentFactory.create(workspace_id=sdr.workspace_id, name="Reviewer")

        with pytest.raises(ToolError, match=r"^A reply needs some text\.$"):
            reply.TOOL.handler(reviewer, {"request_id": asked["id"], "text": "   "})

    def test_is_registered(self) -> None:
        assert TOOLS["reply"] is reply.TOOL

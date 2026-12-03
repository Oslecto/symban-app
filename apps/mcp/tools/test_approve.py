from typing import TYPE_CHECKING

import pytest

from apps.agents.factories import AgentFactory
from apps.agents.usecases import archive_agent
from apps.dispatches.usecases import list_deliveries
from apps.mcp._mcp_helpers import FakeAgent, FakeDomainError
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import approve, get_approval_request, request_approval
from apps.mcp.tools._approval_test_helpers import FakeAnswer
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks.factories import TaskFactory
from apps.workspaces.factories import a_person

if TYPE_CHECKING:
    from apps.agents.models import Agent


@pytest.mark.unit
class TestApprove:
    def test_approves_as_the_calling_agent_in_its_workspace(self) -> None:
        use_case = FakeAnswer("approved")
        tool = approve.build(use_case, (FakeDomainError,))

        result = tool.handler(FakeAgent(id=12, workspace_id=3), {"request_id": 4})

        assert use_case.calls == [(12, 3, 4, None)]
        assert result["approval_request"]["state"] == "approved"
        assert result["approval_request"]["task_key"] == "K10"
        assert result["approval_request"]["answered_by"] == {"kind": "agent", "id": 12}

    def test_passes_the_note(self) -> None:
        use_case = FakeAnswer("approved")
        tool = approve.build(use_case, (FakeDomainError,))

        tool.handler(FakeAgent(), {"request_id": 4, "text": "cc me"})

        assert use_case.calls[0][3] == "cc me"

    def test_passes_the_choices(self) -> None:
        use_case = FakeAnswer("approved")
        tool = approve.build(use_case, (FakeDomainError,))

        tool.handler(FakeAgent(), {"request_id": 4, "choices": ["B"]})
        tool.handler(FakeAgent(), {"request_id": 4})

        assert use_case.choices == [["B"], None]

    def test_idempotent_retry_returns_the_same_answer(self) -> None:
        tool = approve.build(FakeAnswer("approved"), (FakeDomainError,))

        first = tool.handler(FakeAgent(), {"request_id": 4, "text": "first"})
        second = tool.handler(FakeAgent(), {"request_id": 4, "text": "second"})

        assert second == first

    def test_a_superseded_request_is_a_tool_error(self) -> None:
        tool = approve.build(FakeAnswer("approved"), (FakeDomainError,))

        with pytest.raises(ToolError, match=r"^This request was superseded"):
            tool.handler(FakeAgent(), {"request_id": 3})

    def test_requires_a_request_id(self) -> None:
        with pytest.raises(InvalidArguments, match="'request_id' is required"):
            validate_arguments(approve.TOOL.input_schema, {})


@pytest.mark.integration
@pytest.mark.django_db
class TestApproveOnTheRealUseCase:
    def _ask(self, event_id: str = "e1") -> tuple[dict[str, object], "Agent"]:
        task = TaskFactory.create()
        sdr = AgentFactory.create(
            workspace=task.column.board.workspace, name="SDR", webhook_url="https://sdr.example/h"
        )
        asked = request_approval.TOOL.handler(
            sdr, {"task_id": task.pk, "question": "Send?", "event_id": event_id}
        )["approval_request"]
        return asked, sdr

    def test_another_agent_approves(self) -> None:
        asked, sdr = self._ask()
        reviewer = AgentFactory.create(workspace_id=sdr.workspace_id, name="Reviewer")

        result = approve.TOOL.handler(reviewer, {"request_id": asked["id"], "text": "Go"})

        assert result == {
            "approval_request": {
                **asked,
                "state": "approved",
                "answer": "Go",
                "answered_by": {"kind": "agent", "id": reviewer.pk},
            }
        }
        polled = get_approval_request.TOOL.handler(sdr, {"request_id": asked["id"]})[
            "approval_request"
        ]
        # The poll also names who answered and says when (K67).
        assert polled == {
            **result["approval_request"],
            "answered_by": {"kind": "agent", "id": reviewer.pk, "name": "Reviewer"},
            "created_at": polled["created_at"],
            "answered_at": polled["answered_at"],
            "to": None,
        }
        assert polled["answered_at"] is not None

    def test_returns_the_key_of_the_task(self) -> None:
        task = TaskFactory.create(key="K187")
        sdr = AgentFactory.create(workspace=task.column.board.workspace, name="SDR")
        asked = request_approval.TOOL.handler(
            sdr, {"task_id": task.pk, "question": "Send?", "event_id": "e1"}
        )["approval_request"]
        reviewer = AgentFactory.create(workspace_id=sdr.workspace_id, name="Reviewer")

        result = approve.TOOL.handler(reviewer, {"request_id": asked["id"]})

        assert result["approval_request"]["task_key"] == "K187"

    def test_idempotent_double_approve_answers_once(self) -> None:
        asked, sdr = self._ask()
        reviewer = AgentFactory.create(workspace_id=sdr.workspace_id, name="Reviewer")

        first = approve.TOOL.handler(reviewer, {"request_id": asked["id"], "text": "one"})
        second = approve.TOOL.handler(reviewer, {"request_id": asked["id"], "text": "two"})

        assert second == first
        assert first["approval_request"]["answer"] == "one"

    def test_the_asking_agent_cannot_approve_itself(self) -> None:
        asked, sdr = self._ask()

        with pytest.raises(ToolError, match=r"^An agent cannot answer its own"):
            approve.TOOL.handler(sdr, {"request_id": asked["id"]})

    def test_a_withdrawn_request_is_a_tool_error(self) -> None:
        # K109: archiving the asking agent withdrew it; nothing changes.
        asked, sdr = self._ask()
        reviewer = AgentFactory.create(workspace_id=sdr.workspace_id, name="Reviewer")
        archive_agent.execute(sdr.workspace_id, sdr.pk, actor=a_person())

        with pytest.raises(ToolError, match=r"^This request was withdrawn"):
            approve.TOOL.handler(reviewer, {"request_id": asked["id"]})

        polled = get_approval_request.TOOL.handler(reviewer, {"request_id": asked["id"]})
        assert polled["approval_request"]["state"] == "withdrawn"

    def test_is_registered(self) -> None:
        assert TOOLS["approve"] is approve.TOOL

    def test_approving_wakes_the_asking_agent_once(self) -> None:
        asked, sdr = self._ask()
        reviewer = AgentFactory.create(workspace_id=sdr.workspace_id, name="Reviewer")

        for _ in range(2):
            approve.TOOL.handler(reviewer, {"request_id": asked["id"]})

        assert [d.event for d in list_deliveries.execute(sdr.pk)] == ["approval.answered"]
        assert list_deliveries.execute(reviewer.pk) == []


@pytest.mark.integration
@pytest.mark.django_db
class TestApproveWithChoices:
    def _ask(self, *, multiple: bool) -> tuple[int, "Agent", "Agent"]:
        task = TaskFactory.create()
        sdr = AgentFactory.create(
            workspace=task.column.board.workspace, webhook_url="https://sdr.example/h"
        )
        asked = request_approval.TOOL.handler(
            sdr,
            {
                "task_id": task.pk,
                "question": "Which?",
                "options": ["Ship", "Wait", "Drop"],
                "multiple": multiple,
                "event_id": "e1",
            },
        )["approval_request"]
        reviewer = AgentFactory.create(workspace_id=sdr.workspace_id, name="Reviewer")
        return asked["id"], sdr, reviewer

    def test_another_agent_chooses_an_option(self) -> None:
        request_id, sdr, reviewer = self._ask(multiple=False)

        result = approve.TOOL.handler(reviewer, {"request_id": request_id, "choices": ["C"]})

        assert (result["approval_request"]["state"], result["approval_request"]["choices"]) == (
            "approved",
            ["C"],
        )
        polled = get_approval_request.TOOL.handler(sdr, {"request_id": request_id})
        assert polled["approval_request"]["choices"] == ["C"]

    def test_without_choices_it_takes_the_recommended_one(self) -> None:
        request_id, _, reviewer = self._ask(multiple=True)

        result = approve.TOOL.handler(reviewer, {"request_id": request_id})

        assert result["approval_request"]["choices"] == ["A"]

    def test_a_wrong_choice_is_a_tool_error_and_changes_nothing(self) -> None:
        request_id, sdr, reviewer = self._ask(multiple=False)

        with pytest.raises(ToolError, match=r"^Choose exactly one option"):
            approve.TOOL.handler(reviewer, {"request_id": request_id, "choices": ["A", "B"]})

        polled = get_approval_request.TOOL.handler(sdr, {"request_id": request_id})
        assert (polled["approval_request"]["state"], polled["approval_request"]["choices"]) == (
            "open",
            [],
        )

    def test_idempotent_replay_keeps_the_first_choice_and_wakes_once(self) -> None:
        request_id, sdr, reviewer = self._ask(multiple=True)

        first = approve.TOOL.handler(reviewer, {"request_id": request_id, "choices": ["A", "C"]})
        second = approve.TOOL.handler(reviewer, {"request_id": request_id, "choices": ["A", "C"]})

        assert second == first
        assert first["approval_request"]["choices"] == ["A", "C"]
        assert [d.event for d in list_deliveries.execute(sdr.pk)] == ["approval.answered"]

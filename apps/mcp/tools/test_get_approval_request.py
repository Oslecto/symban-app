from dataclasses import replace
from datetime import UTC, datetime

import pytest
from django.utils import timezone

from apps.agents.factories import AgentFactory
from apps.mcp._mcp_helpers import FakeAgent, FakeDomainError
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import get_approval_request, request_approval
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks.domain.answered import ApprovalDetails
from apps.tasks.domain.approvals import ApprovalOption
from apps.tasks.domain.timeline import agent_author
from apps.tasks.factories import TaskFactory

ASKED = ApprovalDetails(
    id=4,
    task_id=10,
    task_key="K10",
    agent_id=7,
    agent_name="SDR",
    question="Send?",
    action_label="Approve",
    state="replied",
    answer="Later.",
    answered_by=agent_author(8, "Lead", "olive"),
    created_at=datetime(2026, 11, 6, 15, 10, tzinfo=UTC),
    answered_at=datetime(2026, 11, 6, 15, 42, 10, tzinfo=UTC),
)


def fake_get_approval_request(workspace_id: int, request_id: int) -> ApprovalDetails:
    if (workspace_id, request_id) != (3, ASKED.id):
        raise FakeDomainError("Approval request not found.")
    return ASKED


TOOL = get_approval_request.build(fake_get_approval_request, (FakeDomainError,))


@pytest.mark.unit
class TestGetApprovalRequest:
    def test_returns_the_request_in_its_state(self) -> None:
        result = TOOL.handler(FakeAgent(workspace_id=3), {"request_id": 4})

        assert result == {
            "approval_request": {
                "id": 4,
                "task_id": 10,
                "task_key": "K10",
                "agent_id": 7,
                "question": "Send?",
                "action_label": "Approve",
                "state": "replied",
                "answer": "Later.",
                "answered_by": {"kind": "agent", "id": 8, "name": "Lead"},
                "created_at": "2026-11-06T15:10:00+00:00",
                "answered_at": "2026-11-06T15:42:10+00:00",
                "options": [],
                "multiple": False,
                "choices": [],
                "to": None,
            }
        }

    def test_returns_the_options_and_the_choices(self) -> None:
        chosen = replace(
            ASKED,
            state="approved",
            options=(ApprovalOption("A", "Ship"), ApprovalOption("B", "Wait")),
            multiple=True,
            choices=("A", "B"),
        )
        tool = get_approval_request.build(lambda w, r: chosen, (FakeDomainError,))

        result = tool.handler(FakeAgent(workspace_id=3), {"request_id": 4})["approval_request"]

        assert (result["options"], result["multiple"], result["choices"]) == (
            [{"key": "A", "label": "Ship"}, {"key": "B", "label": "Wait"}],
            True,
            ["A", "B"],
        )

    def test_hides_a_request_of_another_workspace(self) -> None:
        with pytest.raises(ToolError, match=r"^Approval request not found\.$"):
            TOOL.handler(FakeAgent(workspace_id=4), {"request_id": 4})

    def test_requires_a_request_id(self) -> None:
        with pytest.raises(InvalidArguments, match="'request_id' is required"):
            validate_arguments(TOOL.input_schema, {})


@pytest.mark.integration
@pytest.mark.django_db
class TestGetApprovalRequestOnTheRealUseCase:
    def test_a_superseded_request_reads_as_superseded(self) -> None:
        task = TaskFactory.create()
        sdr = AgentFactory.create(workspace=task.column.board.workspace)
        old = request_approval.TOOL.handler(
            sdr, {"task_id": task.pk, "question": "Old?", "event_id": "e1"}
        )["approval_request"]
        request_approval.TOOL.handler(
            sdr, {"task_id": task.pk, "question": "New?", "event_id": "e2"}
        )

        result = get_approval_request.TOOL.handler(sdr, {"request_id": old["id"]})

        found = result["approval_request"]
        assert found["task_key"] == task.key
        assert found == {
            **old,
            "state": "superseded",
            "created_at": found["created_at"],
            "answered_at": None,
            "to": None,
        }
        assert found["created_at"].startswith(str(timezone.now().year))

    def test_hides_a_request_of_another_workspace(self) -> None:
        task = TaskFactory.create()
        sdr = AgentFactory.create(workspace=task.column.board.workspace)
        asked = request_approval.TOOL.handler(
            sdr, {"task_id": task.pk, "question": "Go?", "event_id": "e1"}
        )["approval_request"]

        with pytest.raises(ToolError, match=r"^Approval request not found\.$"):
            get_approval_request.TOOL.handler(AgentFactory.create(), {"request_id": asked["id"]})

    def test_is_registered(self) -> None:
        assert TOOLS["get_approval_request"] is get_approval_request.TOOL

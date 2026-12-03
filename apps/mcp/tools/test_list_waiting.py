from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from unittest import mock

import pytest
from django.utils import timezone

from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.mcp._mcp_helpers import FakeDomainError, agent_session, workspace_session
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import list_waiting, reply, request_approval
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks.domain.answered import AnsweredPage, AnsweredTask, ApprovalDetails
from apps.tasks.domain.approvals import ApprovalOption
from apps.tasks.domain.cards import WaitingRequest
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.timeline import agent_author
from apps.tasks.domain.waiting import WaitingOnYou, WaitingTask
from apps.tasks.usecases import create_task
from apps.workspaces.factories import WorkspaceFactory, a_person

ASKED_AT = datetime(2026, 11, 6, 15, 10, tzinfo=UTC)
ANSWERED_AT = datetime(2026, 11, 6, 15, 42, 10, tzinfo=UTC)
EMAIL = WaitingTask(
    board_id=2,
    board_name="Sales",
    task_id=10,
    task_key="S10",
    task_title="Email Acme",
    request=WaitingRequest(
        id=4,
        question="Send?",
        action_label="Send",
        agent_id=7,
        agent_name="SDR",
        options=(ApprovalOption("A", "Today"), ApprovalOption("B", "Monday")),
        multiple=True,
    ),
    asked_at=ASKED_AT,
)
ANSWERED = AnsweredTask(
    board_id=2,
    board_name="Sales",
    task_id=11,
    task_key="S11",
    task_title="Call Acme",
    request=ApprovalDetails(
        id=5,
        task_id=11,
        task_key="S11",
        agent_id=7,
        agent_name="SDR",
        question="Option A?",
        action_label="Approve",
        state="replied",
        answer="Go with B.",
        answered_by=agent_author(8, "Lead", "olive"),
        created_at=ASKED_AT,
        answered_at=ANSWERED_AT,
        options=(ApprovalOption("A", "Call"), ApprovalOption("B", "Email")),
        choices=("B",),
    ),
)


def fake_list_waiting(
    workspace_id: int,
    board_id: int | None = None,
    agent_id: int | None = None,
    *,
    within: Collection[int] | None = None,
) -> WaitingOnYou:
    assert within == REACHED
    if board_id not in (None, 2):
        raise FakeDomainError(f"Board {board_id} not found in this workspace.")
    return WaitingOnYou((EMAIL,) if (workspace_id, agent_id) in ((3, None), (3, 7)) else ())


def fake_list_answered(
    workspace_id: int,
    *,
    board_id: int | None,
    agent_id: int | None,
    since: str | None,
    cursor: str | None,
    limit: int,
    within: Collection[int] | None,
) -> AnsweredPage:
    assert within == REACHED
    if cursor == "bad":
        raise FakeDomainError("Invalid cursor.")
    assert (workspace_id, board_id, agent_id, since, limit) == (3, 2, 7, None, 50)
    return AnsweredPage(tasks=(ANSWERED,), cursor=f"after-{cursor}", has_more=True)


# K395.2: what the credential reaches, passed on to the use cases.
REACHED = {2}
TOOL = list_waiting.build(
    fake_list_waiting, fake_list_answered, (FakeDomainError,), lambda auth: REACHED
)
SESSION = workspace_session(3)

EMAIL_JSON = {
    "task": {"id": 10, "key": "S10", "title": "Email Acme", "board_id": 2, "board_name": "Sales"},
    "approval_request": {
        "id": 4,
        "question": "Send?",
        "action_label": "Send",
        "agent": {"id": 7, "name": "SDR"},
        "created_at": "2026-11-06T15:10:00+00:00",
        "answered_at": None,
        "options": [{"key": "A", "label": "Today"}, {"key": "B", "label": "Monday"}],
        "multiple": True,
        "to": None,
    },
}
ANSWERED_JSON = {
    "task": {"id": 11, "key": "S11", "title": "Call Acme", "board_id": 2, "board_name": "Sales"},
    "approval_request": {
        "id": 5,
        "question": "Option A?",
        "action_label": "Approve",
        "agent": {"id": 7, "name": "SDR"},
        "state": "replied",
        "answer": "Go with B.",
        "answered_by": {"kind": "agent", "id": 8, "name": "Lead"},
        "created_at": "2026-11-06T15:10:00+00:00",
        "answered_at": "2026-11-06T15:42:10+00:00",
        "options": [{"key": "A", "label": "Call"}, {"key": "B", "label": "Email"}],
        "multiple": False,
        "choices": ["B"],
        "to": None,
    },
}


@pytest.mark.unit
class TestListWaiting:
    def test_lists_one_entry_per_waiting_task_of_the_workspace(self) -> None:
        assert TOOL.handler(SESSION, {}) == {"count": 1, "waiting": [EMAIL_JSON]}

    def test_filters_by_board(self) -> None:
        assert TOOL.handler(SESSION, {"board_id": 2})["waiting"] == [EMAIL_JSON]

    def test_an_unknown_board_is_a_tool_error(self) -> None:
        with pytest.raises(ToolError, match=r"^Board 9 not found in this workspace\.$"):
            TOOL.handler(SESSION, {"board_id": 9})

    def test_filters_by_the_agent_that_asked(self) -> None:
        assert TOOL.handler(SESSION, {"agent_id": 7})["waiting"] == [EMAIL_JSON]
        assert TOOL.handler(SESSION, {"agent_id": 8})["waiting"] == []

    def test_open_is_the_default_state(self) -> None:
        assert TOOL.handler(SESSION, {"state": "open"}) == {
            "count": 1,
            "waiting": [EMAIL_JSON],
        }

    @pytest.mark.parametrize("name", ["since", "cursor", "limit"])
    def test_paging_arguments_only_apply_to_answered(self, name: str) -> None:
        value: object = 5 if name == "limit" else "x"

        with pytest.raises(
            ToolError, match=r'^since, cursor and limit only apply to state "answered"\.$'
        ):
            TOOL.handler(SESSION, {name: value})

    def test_answered_returns_a_page_with_its_cursor(self) -> None:
        result = TOOL.handler(
            SESSION,
            {"state": "answered", "board_id": 2, "agent_id": 7, "cursor": "c1"},
        )

        assert result == {
            "count": 1,
            "waiting": [ANSWERED_JSON],
            "cursor": "after-c1",
            "has_more": True,
        }

    def test_an_invalid_cursor_is_a_tool_error(self) -> None:
        with pytest.raises(ToolError, match=r"^Invalid cursor\.$"):
            TOOL.handler(SESSION, {"state": "answered", "cursor": "bad"})

    @pytest.mark.parametrize(
        "arguments",
        [{"state": "closed"}, {"limit": 0}, {"limit": 201}, {"agent_id": 0}, {"since": 1}],
    )
    def test_the_schema_refuses_bad_arguments(self, arguments: dict[str, object]) -> None:
        with pytest.raises(InvalidArguments):
            validate_arguments(TOOL.input_schema, arguments)

    def test_board_id_must_be_an_integer(self) -> None:
        with pytest.raises(InvalidArguments, match="'board_id' must be an integer"):
            validate_arguments(TOOL.input_schema, {"board_id": "2"})


@pytest.mark.integration
@pytest.mark.django_db
class TestListWaitingOnTheRealUseCase:
    def test_a_supersede_keeps_one_entry_with_the_new_question(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        sdr = AgentFactory.create(board=board, name="SDR")
        column = list_columns.execute(sdr.workspace_id, board.id)[0]
        task = create_task.execute(
            sdr.workspace_id, column.id, TaskData(title="Email"), actor=a_person()
        )
        for event_id, question in (("e1", "Old?"), ("e2", "New?")):
            request_approval.TOOL.handler(
                sdr, {"task_id": task.pk, "question": question, "event_id": event_id}
            )

        result = list_waiting.TOOL.handler(agent_session(sdr), {})

        assert result["count"] == 1
        [entry] = result["waiting"]
        assert entry["task"] == {
            "id": task.pk,
            "key": task.key,
            "title": "Email",
            "board_id": board.id,
            "board_name": "Sales",
        }
        assert entry["approval_request"]["question"] == "New?"

    def test_answered_lists_the_reply_with_who_gave_it_and_pages_by_cursor(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        sdr = AgentFactory.create(board=board, name="SDR")
        lead = AgentFactory.create(board=board, name="Lead")
        column = list_columns.execute(sdr.workspace_id, board.id)[0]
        task = create_task.execute(
            sdr.workspace_id, column.id, TaskData(title="Email"), actor=a_person()
        )
        asked = request_approval.TOOL.handler(
            sdr, {"task_id": task.pk, "question": "A?", "event_id": "e1"}
        )["approval_request"]
        reply.TOOL.handler(lead, {"request_id": asked["id"], "text": "B."})
        later = timezone.now() + timedelta(minutes=1)

        with mock.patch("apps.tasks.usecases.list_answered.now", return_value=later):
            first = list_waiting.TOOL.handler(
                agent_session(sdr), {"state": "answered", "agent_id": sdr.id}
            )
            again = list_waiting.TOOL.handler(
                agent_session(sdr), {"state": "answered", "cursor": first["cursor"]}
            )

        [entry] = first["waiting"]
        assert entry["task"]["key"] == task.key
        assert entry["approval_request"]["state"] == "replied"
        assert entry["approval_request"]["answer"] == "B."
        assert entry["approval_request"]["answered_by"] == {
            "kind": "agent",
            "id": lead.id,
            "name": "Lead",
        }
        assert (first["count"], first["has_more"]) == (1, False)
        assert (again["count"], again["cursor"]) == (0, first["cursor"])
        assert list_waiting.TOOL.handler(agent_session(sdr), {})["count"] == 0

    def test_an_agent_of_another_workspace_is_a_tool_error(self) -> None:
        sdr, outsider = AgentFactory.create(), AgentFactory.create()

        with pytest.raises(
            ToolError,
            match=rf"^agent_id {outsider.id} is not an agent of your workspace \(list_agents\)\.$",
        ):
            list_waiting.TOOL.handler(agent_session(sdr), {"agent_id": outsider.id})

    def test_is_registered(self) -> None:
        assert TOOLS["list_waiting"] is list_waiting.TOOL

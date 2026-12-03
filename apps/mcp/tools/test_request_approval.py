from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import pytest

from apps.agents.factories import AgentFactory
from apps.mcp._mcp_helpers import FakeAgent, FakeApproval, FakeDomainError, agent_session
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import get_approval_request, get_task, list_waiting, request_approval
from apps.mcp.tools.base import JSONObject, ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks._recipient_helpers import remove_from_workspace
from apps.tasks.factories import TaskFactory
from apps.workspaces.factories import MembershipFactory

if TYPE_CHECKING:
    from apps.agents.models import Agent
    from apps.tasks.models import Task


@dataclass
class FakeRequestApproval:
    """Records each call; deduplicates by (agent, event_id) as the real use
    case does through its processed-event table."""

    calls: list[tuple[int, int, int, str, str | None, str]] = field(default_factory=list)
    opened: dict[tuple[int, str], FakeApproval] = field(default_factory=dict)
    options: list[tuple[list[str] | None, bool]] = field(default_factory=list)
    recipients: list[int | None] = field(default_factory=list)

    def __call__(
        self,
        agent_id: int,
        workspace_id: int,
        task_id: int,
        question: str,
        action_label: str | None,
        event_id: str,
        options: list[str] | None = None,
        multiple: bool = False,
        to_person_id: int | None = None,
    ) -> FakeApproval:
        self.calls.append((agent_id, workspace_id, task_id, question, action_label, event_id))
        self.options.append((options, multiple))
        self.recipients.append(to_person_id)
        if not question.strip():
            raise FakeDomainError("The question is required.")
        key = (agent_id, event_id)
        if key not in self.opened:
            label = action_label or "Approve"
            self.opened[key] = FakeApproval(
                len(self.opened) + 1, task_id, agent_id, question, label
            )
        return self.opened[key]


ARGUMENTS = {"task_id": 10, "question": "Send the email?", "event_id": "evt-1"}


@pytest.mark.unit
class TestRequestApproval:
    def test_asks_as_the_calling_agent_in_its_workspace(self) -> None:
        use_case = FakeRequestApproval()
        tool = request_approval.build(use_case, (FakeDomainError,))

        result = tool.handler(FakeAgent(id=12, workspace_id=3), ARGUMENTS)

        assert use_case.calls == [(12, 3, 10, "Send the email?", None, "evt-1")]
        assert result == {
            "approval_request": {
                "id": 1,
                "task_id": 10,
                "task_key": "K10",
                "agent_id": 12,
                "question": "Send the email?",
                "action_label": "Approve",
                "state": "open",
                "answer": "",
                "answered_by": None,
                "options": [],
                "multiple": False,
                "choices": [],
            }
        }

    def test_passes_the_action_label(self) -> None:
        use_case = FakeRequestApproval()
        tool = request_approval.build(use_case, (FakeDomainError,))

        tool.handler(FakeAgent(), {**ARGUMENTS, "action_label": "Send"})

        assert use_case.calls[0][4] == "Send"

    def test_passes_the_options_and_multiple(self) -> None:
        use_case = FakeRequestApproval()
        tool = request_approval.build(use_case, (FakeDomainError,))

        tool.handler(FakeAgent(), {**ARGUMENTS, "options": ["Ship", "Wait"], "multiple": True})
        tool.handler(FakeAgent(), {**ARGUMENTS, "event_id": "evt-2"})

        assert use_case.options == [(["Ship", "Wait"], True), (None, False)]

    def test_passes_the_person_asked(self) -> None:
        use_case = FakeRequestApproval()
        tool = request_approval.build(use_case, (FakeDomainError,))

        tool.handler(FakeAgent(), {**ARGUMENTS, "to_person_id": 7})
        tool.handler(FakeAgent(), {**ARGUMENTS, "event_id": "evt-2"})

        assert use_case.recipients == [7, None]

    def test_the_person_asked_is_a_positive_id(self) -> None:
        tool = request_approval.build(FakeRequestApproval(), (FakeDomainError,))

        with pytest.raises(InvalidArguments, match="to_person_id"):
            validate_arguments(tool.input_schema, {**ARGUMENTS, "as_agent": 1, "to_person_id": 0})

    def test_replay_with_the_same_event_id_returns_the_same_request(self) -> None:
        use_case = FakeRequestApproval()
        tool = request_approval.build(use_case, (FakeDomainError,))

        first = tool.handler(FakeAgent(id=12), ARGUMENTS)
        second = tool.handler(FakeAgent(id=12), ARGUMENTS)

        assert first == second
        assert use_case.calls[0] == use_case.calls[1]

    def test_returns_a_domain_error_as_a_tool_error(self) -> None:
        tool = request_approval.build(FakeRequestApproval(), (FakeDomainError,))

        with pytest.raises(ToolError, match=r"^The question is required\.$"):
            tool.handler(FakeAgent(), {**ARGUMENTS, "question": "  "})

    @pytest.mark.parametrize("missing", ["task_id", "question", "event_id"])
    def test_requires(self, missing: str) -> None:
        tool = request_approval.build(FakeRequestApproval(), (FakeDomainError,))
        arguments = {name: value for name, value in ARGUMENTS.items() if name != missing}

        with pytest.raises(InvalidArguments, match=f"'{missing}' is required"):
            validate_arguments(tool.input_schema, arguments)


@pytest.mark.integration
@pytest.mark.django_db
class TestRequestApprovalOnTheRealUseCase:
    @pytest.fixture
    def task(self) -> "Task":
        return TaskFactory.create()

    @pytest.fixture
    def sdr(self, task: "Task") -> "Agent":
        return AgentFactory.create(workspace=task.column.board.workspace, name="SDR")

    def _states(self, agent: "Agent", ids: list[int]) -> list[str]:
        return [
            get_approval_request.TOOL.handler(agent, {"request_id": request_id})[
                "approval_request"
            ]["state"]
            for request_id in ids
        ]

    def test_opens_a_request(self, task: "Task", sdr: "Agent") -> None:
        result = request_approval.TOOL.handler(
            sdr,
            {"task_id": task.pk, "question": " Send? ", "action_label": "Send", "event_id": "e1"},
        )

        assert result["approval_request"] == {
            "id": result["approval_request"]["id"],
            "task_id": task.pk,
            "task_key": task.key,
            "agent_id": sdr.pk,
            "question": "Send?",
            "action_label": "Send",
            "state": "open",
            "answer": "",
            "answered_by": None,
            "options": [],
            "multiple": False,
            "choices": [],
        }

    def test_a_new_request_supersedes_the_open_one(self, task: "Task", sdr: "Agent") -> None:
        first = request_approval.TOOL.handler(
            sdr, {"task_id": task.pk, "question": "Old?", "event_id": "e1"}
        )
        second = request_approval.TOOL.handler(
            sdr, {"task_id": task.pk, "question": "New?", "event_id": "e2"}
        )

        ids = [first["approval_request"]["id"], second["approval_request"]["id"]]
        assert self._states(sdr, ids) == ["superseded", "open"]

    def test_replay_with_the_same_event_id_opens_one_request(
        self, task: "Task", sdr: "Agent"
    ) -> None:
        arguments = {"task_id": task.pk, "question": "Send?", "event_id": "e1"}

        first = request_approval.TOOL.handler(sdr, arguments)
        second = request_approval.TOOL.handler(sdr, arguments)

        assert second == first
        assert self._states(sdr, [first["approval_request"]["id"]]) == ["open"]

    def test_rejects_a_task_of_another_workspace(self, task: "Task") -> None:
        with pytest.raises(ToolError, match=r"^Task not found\.$"):
            request_approval.TOOL.handler(
                AgentFactory.create(), {"task_id": task.pk, "question": "Go?", "event_id": "e1"}
            )

    def test_is_registered(self) -> None:
        assert TOOLS["request_approval"] is request_approval.TOOL


@pytest.mark.integration
@pytest.mark.django_db
class TestRequestApprovalWithOptions:
    def test_opens_a_request_with_keyed_options(self) -> None:
        task = TaskFactory.create()
        sdr = AgentFactory.create(workspace=task.column.board.workspace)

        result = request_approval.TOOL.handler(
            sdr,
            {
                "task_id": task.pk,
                "question": "Which?",
                "options": ["Ship", "Wait"],
                "multiple": True,
                "event_id": "e1",
            },
        )["approval_request"]

        assert (result["options"], result["multiple"], result["choices"]) == (
            [{"key": "A", "label": "Ship"}, {"key": "B", "label": "Wait"}],
            True,
            [],
        )

    def test_replay_with_options_opens_one_request(self) -> None:
        task = TaskFactory.create()
        sdr = AgentFactory.create(workspace=task.column.board.workspace)
        arguments = {"task_id": task.pk, "question": "Which?", "options": ["Ship", "Wait"]}

        first, second = (
            request_approval.TOOL.handler(sdr, {**arguments, "event_id": "e1"}) for _ in range(2)
        )

        assert first == second

    def test_invalid_options_are_a_tool_error(self) -> None:
        task = TaskFactory.create()
        sdr = AgentFactory.create(workspace=task.column.board.workspace)

        with pytest.raises(ToolError, match=r"^multiple needs options"):
            request_approval.TOOL.handler(
                sdr, {"task_id": task.pk, "question": "Q?", "multiple": True, "event_id": "e1"}
            )


@pytest.mark.integration
@pytest.mark.django_db
class TestRequestApprovalToAPerson:
    """K413: ask one person; the reads name them as `to`."""

    @pytest.fixture
    def task(self) -> "Task":
        return TaskFactory.create()

    @pytest.fixture
    def sdr(self, task: "Task") -> "Agent":
        return AgentFactory.create(board=task.column.board, name="SDR")

    @pytest.fixture
    def ana(self, task: "Task") -> int:
        return MembershipFactory.create(
            workspace=task.column.board.workspace, user__first_name="Ana", user__last_name="Souza"
        ).user_id

    def _ask(self, sdr: "Agent", task: "Task", person_id: int, event_id: str = "e1") -> JSONObject:
        arguments = {"task_id": task.pk, "question": "Go?", "event_id": event_id}
        result = request_approval.TOOL.handler(sdr, {**arguments, "to_person_id": person_id})
        return result["approval_request"]

    def test_every_read_names_the_person_asked(self, task: "Task", sdr: "Agent", ana: int) -> None:
        request_id = self._ask(sdr, task, ana)["id"]
        to = {"id": ana, "name": "Ana Souza"}

        got = get_approval_request.TOOL.handler(sdr, {"request_id": request_id})
        (waiting,) = list_waiting.TOOL.handler(agent_session(sdr), {})["waiting"]
        detail = get_task.TOOL.handler(sdr, {"task_id": task.pk})

        assert got["approval_request"]["to"] == to
        assert waiting["approval_request"]["to"] == to
        assert detail["task"]["approval_request"]["to"] == to

    def test_a_request_for_anyone_reads_as_to_null(self, task: "Task", sdr: "Agent") -> None:
        request_approval.TOOL.handler(
            sdr, {"task_id": task.pk, "question": "Go?", "event_id": "e1"}
        )

        (waiting,) = list_waiting.TOOL.handler(agent_session(sdr), {})["waiting"]

        assert waiting["approval_request"]["to"] is None

    def test_refuses_a_person_without_access_as_a_tool_error(
        self, task: "Task", sdr: "Agent"
    ) -> None:
        board = task.column.board
        board.visibility = "private"
        board.save(update_fields=["visibility"])
        outsider = MembershipFactory.create(workspace=board.workspace).user_id

        with pytest.raises(ToolError, match=rf"^Cannot ask person {outsider}: ask an active"):
            self._ask(sdr, task, outsider)

        assert list_waiting.TOOL.handler(agent_session(sdr), {})["waiting"] == []

    def test_a_person_of_another_workspace_is_refused_and_never_named(
        self, task: "Task", sdr: "Agent"
    ) -> None:
        stranger = MembershipFactory.create(user__first_name="Zed").user_id

        with pytest.raises(ToolError) as refused:
            self._ask(sdr, task, stranger)

        assert "Zed" not in str(refused.value)
        assert list_waiting.TOOL.handler(agent_session(sdr), {})["waiting"] == []

    def test_replay_keeps_the_first_person(self, task: "Task", sdr: "Agent", ana: int) -> None:
        bia = MembershipFactory.create(workspace=task.column.board.workspace).user_id

        first = self._ask(sdr, task, ana)
        replay = self._ask(sdr, task, bia)

        assert replay == first
        (waiting,) = list_waiting.TOOL.handler(agent_session(sdr), {})["waiting"]
        assert waiting["approval_request"]["to"] == {"id": ana, "name": "Ana Souza"}

    def test_someone_who_left_is_never_named(self, task: "Task", sdr: "Agent", ana: int) -> None:
        request_id = self._ask(sdr, task, ana)["id"]
        remove_from_workspace(ana)

        got = get_approval_request.TOOL.handler(sdr, {"request_id": request_id})

        assert got["approval_request"]["to"] is None

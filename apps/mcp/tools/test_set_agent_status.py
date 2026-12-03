from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.mcp._mcp_helpers import FakeAgent, FakeDomainError
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import set_agent_status
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import assign_task, list_activity, list_task_cards
from apps.workspaces.factories import WorkspaceFactory

if TYPE_CHECKING:
    from apps.agents.models import Agent
    from apps.boards.models import Board
    from apps.tasks.models import Task


@dataclass
class FakeSetAgentStatus:
    """Task 10 has agents 12 and 13 assigned, each with its own status
    (K1.3). Setting a status mirrors state, as the real use case must."""

    statuses: dict[tuple[int, int], str] = field(
        default_factory=lambda: {(10, 12): "none", (10, 13): "none"}
    )

    def __call__(self, agent_id: int, task_id: int, status: str, message: str = "") -> None:
        if (task_id, agent_id) not in self.statuses:
            raise FakeDomainError("You are not assigned to this task.")
        self.statuses[(task_id, agent_id)] = status


@pytest.mark.unit
class TestSetAgentStatus:
    def test_sets_the_status_of_the_calling_agent_only(self) -> None:
        use_case = FakeSetAgentStatus()
        tool = set_agent_status.build(use_case, (FakeDomainError,))

        result = tool.handler(FakeAgent(id=12), {"task_id": 10, "status": "working"})

        assert result == {"task_id": 10, "status": "working"}
        assert use_case.statuses == {(10, 12): "working", (10, 13): "none"}

    def test_replay_ends_in_the_same_state(self) -> None:
        use_case = FakeSetAgentStatus()
        tool = set_agent_status.build(use_case, (FakeDomainError,))

        first = tool.handler(FakeAgent(id=12), {"task_id": 10, "status": "stopped"})
        second = tool.handler(FakeAgent(id=12), {"task_id": 10, "status": "stopped"})

        assert first == second
        assert use_case.statuses[(10, 12)] == "stopped"

    def test_rejects_an_agent_not_assigned_to_the_task(self) -> None:
        tool = set_agent_status.build(FakeSetAgentStatus(), (FakeDomainError,))

        with pytest.raises(ToolError, match=r"^You are not assigned to this task\.$"):
            tool.handler(FakeAgent(id=99), {"task_id": 10, "status": "working"})

    def test_rejects_waiting(self) -> None:
        # 'Waiting on you' comes from an approval request (#22), not a status.
        tool = set_agent_status.build(FakeSetAgentStatus(), (FakeDomainError,))

        with pytest.raises(InvalidArguments, match="'status' must be one of"):
            validate_arguments(
                tool.input_schema, {"task_id": 10, "status": "waiting", "as_agent": 1}
            )

    def test_takes_no_agent_argument(self) -> None:
        # as_agent decides whose status changes (K31.2); there is no other
        # agent to name.
        tool = set_agent_status.build(FakeSetAgentStatus(), (FakeDomainError,))

        with pytest.raises(InvalidArguments, match="Unknown argument 'agent_id'"):
            validate_arguments(
                tool.input_schema,
                {"task_id": 10, "status": "working", "agent_id": 13, "as_agent": 1},
            )


def _statuses_on_the_card(workspace_id: int, board_id: int) -> list[tuple[str, str]]:
    card = list_task_cards.execute(workspace_id, board_id)[0]
    return [(assignee.name, assignee.status.value) for assignee in card.assignees]


@pytest.mark.integration
@pytest.mark.django_db
class TestSetAgentStatusOnTheRealUseCase:
    @pytest.fixture
    def board(self) -> "Board":
        workspace = WorkspaceFactory.create()
        return create_board.execute(workspace.id, BoardData(name="Sales"))

    @pytest.fixture
    def task(self, board: "Board") -> "Task":
        todo = list_columns.execute(board.workspace_id, board.id)[0]
        return TaskFactory.create(column=todo, position=0)

    def _assign(self, task: "Task", name: str) -> "Agent":
        agent = AgentFactory.create(workspace_id=task.column.board.workspace_id, name=name)
        assign_task.execute(
            agent.workspace_id, task.pk, Actor.agent(agent.pk), actor=Actor.agent(agent.pk)
        )
        return agent

    def test_sets_the_calling_agent_status_on_the_card(self, board: "Board", task: "Task") -> None:
        coder = self._assign(task, "Coder")
        self._assign(task, "Reviewer")

        result = set_agent_status.TOOL.handler(coder, {"task_id": task.pk, "status": "working"})

        assert result == {"task_id": task.pk, "status": "working"}
        assert _statuses_on_the_card(board.workspace_id, board.id) == [
            ("Coder", "working"),
            ("Reviewer", "none"),
        ]

    def test_a_message_says_why_on_the_timeline(self, board: "Board", task: "Task") -> None:
        coder = self._assign(task, "Coder")

        set_agent_status.TOOL.handler(
            coder, {"task_id": task.pk, "status": "stopped", "message": "Waiting for the API key"}
        )

        entry = list_activity.execute(board.workspace_id, task.pk)[-1]
        assert (entry.kind, entry.author.name, entry.text) == (
            "status_changed",
            "Coder",
            "Waiting for the API key",
        )

    def test_replay_ends_in_the_state_of_one_call(self, board: "Board", task: "Task") -> None:
        coder = self._assign(task, "Coder")
        arguments = {"task_id": task.pk, "status": "stopped"}

        first = set_agent_status.TOOL.handler(coder, arguments)
        second = set_agent_status.TOOL.handler(coder, arguments)

        assert first == second == {"task_id": task.pk, "status": "stopped"}
        assert _statuses_on_the_card(board.workspace_id, board.id) == [("Coder", "stopped")]

    def test_rejects_an_agent_not_assigned_to_the_task(self, task: "Task") -> None:
        outsider = AgentFactory.create(workspace_id=task.column.board.workspace_id)

        before = list_activity.execute(task.column.board.workspace_id, task.pk)

        with pytest.raises(ToolError, match=r"^This agent is not assigned to the task\.$"):
            set_agent_status.TOOL.handler(outsider, {"task_id": task.pk, "status": "working"})

        assert list_activity.execute(task.column.board.workspace_id, task.pk) == before

    @pytest.mark.parametrize("status", ["waiting", "done"])
    def test_rejects_an_unknown_status_even_past_the_schema(
        self, task: "Task", status: str
    ) -> None:
        coder = self._assign(task, "Coder")

        with pytest.raises(ToolError, match=r"^Agent status must be one of: "):
            set_agent_status.TOOL.handler(coder, {"task_id": task.pk, "status": status})

    def test_is_registered(self) -> None:
        assert TOOLS["set_agent_status"] is set_agent_status.TOOL

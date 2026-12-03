import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory
from apps.dispatches._dispatch_helpers import agent_with_webhook
from apps.dispatches.usecases import list_deliveries
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools import assign_task
from apps.mcp.tools.base import ToolError
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import get_task_card
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory


def _caller(agent_id: int, workspace_id: int) -> FakeAgent:
    return FakeAgent(id=agent_id, workspace_id=workspace_id)


def _assignees(workspace_id: int, task_id: int) -> list[Actor]:
    return [a.actor for a in get_task_card.execute(workspace_id, task_id).assignees]


@pytest.mark.integration
@pytest.mark.django_db
class TestAssignTask:
    def test_assigning_another_agent_triggers_it(self) -> None:
        task = TaskFactory.create()
        coder, reviewer = agent_with_webhook(task), agent_with_webhook(task)
        ws = coder.workspace_id

        result = assign_task.TOOL.handler(
            _caller(coder.id, ws), {"task_id": task.id, "agent_id": reviewer.id}
        )

        assert result == {"task_id": task.id, "assignee": {"agent_id": reviewer.id}}
        assert _assignees(ws, task.id) == [Actor.agent(reviewer.id)]
        assert [(d.event, d.task_id) for d in list_deliveries.execute(reviewer.id)] == [
            ("task.assigned", task.id)
        ]

    def test_assigning_itself_assigns_without_triggering(self) -> None:
        task = TaskFactory.create()
        coder = agent_with_webhook(task)

        assign_task.TOOL.handler(
            _caller(coder.id, coder.workspace_id), {"task_id": task.id, "agent_id": coder.id}
        )

        assert _assignees(coder.workspace_id, task.id) == [Actor.agent(coder.id)]
        assert list_deliveries.execute(coder.id) == []

    def test_replay_assigns_and_triggers_once(self) -> None:
        task = TaskFactory.create()
        coder, reviewer = agent_with_webhook(task), agent_with_webhook(task)
        arguments = {"task_id": task.id, "agent_id": reviewer.id}

        for _ in range(2):
            assign_task.TOOL.handler(_caller(coder.id, coder.workspace_id), arguments)

        assert _assignees(coder.workspace_id, task.id) == [Actor.agent(reviewer.id)]
        assert len(list_deliveries.execute(reviewer.id)) == 1

    def test_assigns_a_person(self) -> None:
        task = TaskFactory.create()
        coder = agent_with_webhook(task)
        ana = MembershipFactory.create(workspace_id=coder.workspace_id).user

        assign_task.TOOL.handler(
            _caller(coder.id, coder.workspace_id), {"task_id": task.id, "person_id": ana.id}
        )

        assert _assignees(coder.workspace_id, task.id) == [Actor.person(ana.id)]

    @pytest.mark.parametrize("arguments", [{}, {"agent_id": 1, "person_id": 1}])
    def test_needs_exactly_one_assignee(self, arguments: dict[str, int]) -> None:
        task = TaskFactory.create()
        coder = agent_with_webhook(task)

        with pytest.raises(ToolError, match="exactly one of agent_id or person_id"):
            assign_task.TOOL.handler(
                _caller(coder.id, coder.workspace_id), {"task_id": task.id, **arguments}
            )

        assert _assignees(coder.workspace_id, task.id) == []

    def test_replace_drops_the_other_agents_and_keeps_people(self) -> None:
        task = TaskFactory.create()
        coder, reviewer = agent_with_webhook(task), agent_with_webhook(task)
        ws = coder.workspace_id
        ana = MembershipFactory.create(workspace_id=ws).user
        for arguments in ({"agent_id": coder.id}, {"person_id": ana.id}):
            assign_task.TOOL.handler(_caller(coder.id, ws), {"task_id": task.id, **arguments})

        result = assign_task.TOOL.handler(
            _caller(coder.id, ws), {"task_id": task.id, "agent_id": reviewer.id, "replace": True}
        )

        assert result == {"task_id": task.id, "assignee": {"agent_id": reviewer.id}}
        assert _assignees(ws, task.id) == [Actor.person(ana.id), Actor.agent(reviewer.id)]

    def test_idempotent_replace_reaches_the_same_state(self) -> None:
        task = TaskFactory.create()
        coder, reviewer = agent_with_webhook(task), agent_with_webhook(task)
        ws = coder.workspace_id
        assign_task.TOOL.handler(_caller(coder.id, ws), {"task_id": task.id, "agent_id": coder.id})
        arguments = {"task_id": task.id, "agent_id": reviewer.id, "replace": True}

        for _ in range(2):
            assign_task.TOOL.handler(_caller(coder.id, ws), arguments)

        assert _assignees(ws, task.id) == [Actor.agent(reviewer.id)]
        assert len(list_deliveries.execute(reviewer.id)) == 1

    def test_replace_with_a_person_is_a_tool_error(self) -> None:
        task = TaskFactory.create()
        coder = agent_with_webhook(task)
        ana = MembershipFactory.create(workspace_id=coder.workspace_id).user

        with pytest.raises(
            ToolError, match=r"^replace works with agent_id only; people are never replaced\.$"
        ):
            assign_task.TOOL.handler(
                _caller(coder.id, coder.workspace_id),
                {"task_id": task.id, "person_id": ana.id, "replace": True},
            )

        assert _assignees(coder.workspace_id, task.id) == []

    def test_a_task_of_another_workspace_is_a_tool_error(self) -> None:
        task = TaskFactory.create()
        coder = agent_with_webhook(task)
        other = WorkspaceFactory.create()

        with pytest.raises(ToolError, match="Task not found"):
            assign_task.TOOL.handler(
                _caller(coder.id, other.id), {"task_id": task.id, "agent_id": coder.id}
            )


@pytest.mark.integration
@pytest.mark.django_db
class TestAssignTaskAcrossBoards:
    def test_an_agent_of_another_board_is_a_tool_error_and_nothing_changes(self) -> None:
        task = TaskFactory.create(column__board__name="Kanban IA")
        board = task.column.board
        coder = agent_with_webhook(task)
        security = BoardFactory.create(workspace_id=board.workspace_id, name="Security")
        scanner = AgentFactory.create(board=security)

        with pytest.raises(
            ToolError,
            match=(
                rf'^agent_id {scanner.id} belongs to board "Security", not to this '
                rf'task\'s board "Kanban IA" \(list_agents with board_id={board.id}\)\.$'
            ),
        ):
            assign_task.TOOL.handler(
                _caller(coder.id, board.workspace_id), {"task_id": task.id, "agent_id": scanner.id}
            )

        assert _assignees(board.workspace_id, task.id) == []
        assert list_deliveries.execute(scanner.id) == []

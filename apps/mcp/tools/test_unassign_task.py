import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools import unassign_task
from apps.mcp.tools.base import ToolError
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import assign_task, get_task_card, list_activity
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory


class Assigned:
    """A task with an agent (the caller) and a person on it."""

    def __init__(self) -> None:
        self.task = TaskFactory.create()
        self.ws = self.task.column.board.workspace_id
        self.coder = AgentFactory.create(workspace_id=self.ws)
        self.ana = MembershipFactory.create(workspace_id=self.ws).user
        for assignee in (Actor.agent(self.coder.id), Actor.person(self.ana.id)):
            assign_task.execute(self.ws, self.task.id, assignee, actor=Actor.agent(self.coder.id))

    def unassign(self, arguments: dict[str, int], workspace_id: int | None = None) -> object:
        caller = FakeAgent(id=self.coder.id, workspace_id=workspace_id or self.ws)
        return unassign_task.TOOL.handler(caller, {"task_id": self.task.id, **arguments})

    def assignees(self) -> list[Actor]:
        return [a.actor for a in get_task_card.execute(self.ws, self.task.id).assignees]

    def unassigned_entries(self) -> list[tuple[str, int | None]]:
        """Who wrote each "unassigned" timeline entry: (author kind, id)."""
        return [
            (entry.author.kind, entry.author.id)
            for entry in list_activity.execute(self.ws, self.task.id)
            if entry.kind == "unassigned"
        ]


@pytest.fixture
def assigned(db: None) -> Assigned:
    return Assigned()


@pytest.mark.integration
@pytest.mark.django_db
class TestUnassignTask:
    def test_removes_a_person_as_the_calling_agent(self, assigned: Assigned) -> None:
        result = assigned.unassign({"person_id": assigned.ana.id})

        assert result == {"task_id": assigned.task.id, "assignee": {"person_id": assigned.ana.id}}
        assert assigned.assignees() == [Actor.agent(assigned.coder.id)]
        assert assigned.unassigned_entries() == [("agent", assigned.coder.id)]

    def test_an_agent_can_take_itself_off(self, assigned: Assigned) -> None:
        assigned.unassign({"agent_id": assigned.coder.id})

        assert assigned.assignees() == [Actor.person(assigned.ana.id)]

    def test_replay_removes_once_and_writes_one_entry(self, assigned: Assigned) -> None:
        for _ in range(2):
            result = assigned.unassign({"person_id": assigned.ana.id})

        assert result == {"task_id": assigned.task.id, "assignee": {"person_id": assigned.ana.id}}
        assert assigned.assignees() == [Actor.agent(assigned.coder.id)]
        assert len(assigned.unassigned_entries()) == 1

    @pytest.mark.parametrize("arguments", [{}, {"agent_id": 1, "person_id": 1}])
    def test_needs_exactly_one_assignee(
        self, assigned: Assigned, arguments: dict[str, int]
    ) -> None:
        with pytest.raises(ToolError, match="exactly one of agent_id or person_id"):
            assigned.unassign(arguments)

        assert len(assigned.assignees()) == 2

    def test_a_task_of_another_workspace_is_a_tool_error(self, assigned: Assigned) -> None:
        other = WorkspaceFactory.create()

        with pytest.raises(ToolError, match="Task not found"):
            assigned.unassign({"person_id": assigned.ana.id}, workspace_id=other.id)

        assert len(assigned.assignees()) == 2

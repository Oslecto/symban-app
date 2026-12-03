from typing import TYPE_CHECKING

import pytest

from apps.agents.factories import AgentFactory
from apps.dispatches._dispatch_helpers import TEST_SECRET, agent_with_webhook
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import dispatch_to_agent, last_task_deliveries
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.factories import TaskFactory
from apps.workspaces.factories import WorkspaceFactory

if TYPE_CHECKING:
    from apps.agents.models import Agent
    from apps.tasks.models import Task


def _named_agent(task: "Task", name: str) -> "Agent":
    return AgentFactory.create(
        workspace=task.column.board.workspace,
        name=name,
        webhook_url="https://agent.example/hook",
        webhook_secret=TEST_SECRET,
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestLastTaskDeliveries:
    def test_the_newest_delivery_of_each_agent_on_the_task_by_agent_name(self) -> None:
        task = TaskFactory.create()
        reviewer, coder = _named_agent(task, "Reviewer"), _named_agent(task, "Coder")
        dispatch_to_agent.execute(coder.id, DispatchEvent.TASK_ASSIGNED, task.id)
        newest = dispatch_to_agent.execute(
            coder.id, DispatchEvent.TASK_ENTERED_TRIGGER_COLUMN, task.id
        )
        reviewed = dispatch_to_agent.execute(reviewer.id, DispatchEvent.TASK_ASSIGNED, task.id)
        dispatch_to_agent.execute(coder.id, DispatchEvent.TASK_ASSIGNED, TaskFactory.create().id)

        found = last_task_deliveries.execute(task.column.board.workspace_id, task.id)

        assert [(d.agent_id, d.agent_name, d.delivery.dispatch_id) for d in found] == [
            (coder.id, "Coder", str(newest)),
            (reviewer.id, "Reviewer", str(reviewed)),
        ]
        assert (found[0].delivery.event, found[0].delivery.status) == (
            "task.entered_trigger_column",
            "pending",
        )

    def test_a_task_never_dispatched_has_none(self) -> None:
        task = TaskFactory.create()
        AgentFactory.create(workspace=task.column.board.workspace)

        assert last_task_deliveries.execute(task.column.board.workspace_id, task.id) == []

    def test_hides_a_task_of_another_workspace_like_a_missing_one(self) -> None:
        task = TaskFactory.create()
        dispatch_to_agent.execute(agent_with_webhook(task).id, DispatchEvent.TASK_ASSIGNED, task.id)

        with pytest.raises(TaskNotFound):
            last_task_deliveries.execute(WorkspaceFactory.create().id, task.id)

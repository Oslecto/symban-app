import pytest

from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.factories import AgentFactory
from apps.dispatches._dispatch_helpers import agent_with_webhook
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import dispatch_to_agent, list_agent_deliveries
from apps.tasks.factories import TaskFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestListAgentDeliveries:
    def test_lists_the_deliveries_of_an_agent_of_the_workspace(self) -> None:
        task = TaskFactory.create()
        coder, other = agent_with_webhook(task), agent_with_webhook(task)
        assigned = dispatch_to_agent.execute(coder.id, DispatchEvent.TASK_ASSIGNED, task.id)
        test = dispatch_to_agent.execute(coder.id, DispatchEvent.TEST, None)
        dispatch_to_agent.execute(other.id, DispatchEvent.TEST, None)

        result = list_agent_deliveries.execute(coder.workspace_id, coder.id)

        assert [d.dispatch_id for d in result] == [str(test), str(assigned)]

    def test_filters_by_task_and_caps_with_limit(self) -> None:
        task = TaskFactory.create()
        coder = agent_with_webhook(task)
        for _ in range(3):
            dispatch_to_agent.execute(coder.id, DispatchEvent.TASK_ASSIGNED, task.id)
        dispatch_to_agent.execute(coder.id, DispatchEvent.TEST, None)

        result = list_agent_deliveries.execute(
            coder.workspace_id, coder.id, task_id=task.id, limit=2
        )

        assert [d.task_id for d in result] == [task.id, task.id]

    def test_an_agent_of_another_workspace_reads_like_a_missing_one(self) -> None:
        theirs = agent_with_webhook()
        dispatch_to_agent.execute(theirs.id, DispatchEvent.TEST, None)
        mine = AgentFactory.create()

        with pytest.raises(AgentNotFound):
            list_agent_deliveries.execute(mine.workspace_id, theirs.id)

    def test_an_unknown_agent_is_not_found(self) -> None:
        mine = AgentFactory.create()

        with pytest.raises(AgentNotFound):
            list_agent_deliveries.execute(mine.workspace_id, mine.id + 1000)

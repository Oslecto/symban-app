from uuid import UUID

import pytest
from django_q.models import OrmQ

from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.factories import AgentFactory
from apps.dispatches._dispatch_helpers import agent_with_webhook
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.domain.exceptions import NoWebhookUrl
from apps.dispatches.domain.summaries import DeliverySummary
from apps.dispatches.gateways import delivery_gateway
from apps.dispatches.usecases import (
    dispatch_to_agent,
    last_deliveries,
    list_deliveries,
    send_test_dispatch,
)
from apps.tasks.factories import TaskFactory
from apps.workspaces.factories import WorkspaceFactory


def _fail(dispatch_id: UUID, code: int, error: str) -> None:
    row = delivery_gateway.find(dispatch_id)
    assert row is not None
    delivery_gateway.claim_attempt(row.pk, row.attempts)
    delivery_gateway.mark_failed(row.pk, row.attempts + 1, code, error)


@pytest.mark.integration
@pytest.mark.django_db
class TestSendTestDispatch:
    def test_queues_a_test_dispatch_to_the_agent(self) -> None:
        agent = agent_with_webhook()

        dispatch_id = send_test_dispatch.execute(agent.workspace_id, agent.id)

        (summary,) = list_deliveries.execute(agent.id)
        assert (summary.dispatch_id, summary.event, summary.task_id, summary.status) == (
            str(dispatch_id),
            "test",
            None,
            "pending",
        )

    def test_refuses_an_agent_without_a_webhook_url(self) -> None:
        agent = AgentFactory.create()

        with pytest.raises(NoWebhookUrl, match="Save a webhook URL"):
            send_test_dispatch.execute(agent.workspace_id, agent.id)

        assert list_deliveries.execute(agent.id) == []

    def test_refuses_an_agent_of_another_workspace(self) -> None:
        agent = agent_with_webhook()

        with pytest.raises(AgentNotFound):
            send_test_dispatch.execute(WorkspaceFactory.create().id, agent.id)

        assert list_deliveries.execute(agent.id) == []
        assert not OrmQ.objects.exists()


@pytest.mark.integration
@pytest.mark.django_db
class TestLastDeliveries:
    def test_is_the_newest_delivery_of_each_agent_of_the_workspace(self) -> None:
        task = TaskFactory.create()
        coder = agent_with_webhook(task)
        idle = AgentFactory.create(workspace=coder.workspace)
        theirs = agent_with_webhook()
        dispatch_to_agent.execute(coder.id, DispatchEvent.TEST, None)
        newest = dispatch_to_agent.execute(coder.id, DispatchEvent.TASK_ASSIGNED, task.id)
        _fail(newest, 410, "HTTP 410: the agent refused the webhook.")
        dispatch_to_agent.execute(theirs.id, DispatchEvent.TEST, None)

        result = last_deliveries.execute(coder.workspace_id)

        assert list(result) == [coder.id]
        summary = result[coder.id]
        assert (summary.dispatch_id, summary.status, summary.last_status_code) == (
            str(newest),
            "failed",
            410,
        )
        assert summary.last_error == "HTTP 410: the agent refused the webhook."
        assert idle.id not in result


@pytest.mark.integration
@pytest.mark.django_db
class TestListDeliveries:
    def test_lists_the_agents_own_deliveries_newest_first_optionally_for_one_task(
        self,
    ) -> None:
        task, other_task = TaskFactory.create(), TaskFactory.create()
        agent = agent_with_webhook(task)
        someone_else = agent_with_webhook(task)
        first = dispatch_to_agent.execute(agent.id, DispatchEvent.TASK_ASSIGNED, task.id)
        test = dispatch_to_agent.execute(agent.id, DispatchEvent.TEST, None)
        dispatch_to_agent.execute(agent.id, DispatchEvent.TASK_ASSIGNED, other_task.id)
        dispatch_to_agent.execute(someone_else.id, DispatchEvent.TASK_ASSIGNED, task.id)

        everything = list_deliveries.execute(agent.id)
        for_task = list_deliveries.execute(agent.id, task_id=task.id)

        assert len(everything) == 3
        assert everything[1].dispatch_id == str(test)
        assert [d.dispatch_id for d in for_task] == [str(first)]
        assert isinstance(for_task[0], DeliverySummary)

    def test_is_capped_by_the_limit(self) -> None:
        agent = agent_with_webhook()
        for _ in range(3):
            dispatch_to_agent.execute(agent.id, DispatchEvent.TEST, None)

        assert len(list_deliveries.execute(agent.id, limit=2)) == 2

    def test_never_returns_more_than_the_maximum(self, monkeypatch: pytest.MonkeyPatch) -> None:
        agent = agent_with_webhook()
        for _ in range(3):
            dispatch_to_agent.execute(agent.id, DispatchEvent.TEST, None)
        monkeypatch.setattr(list_deliveries, "MAX_LIMIT", 2)

        assert len(list_deliveries.execute(agent.id, limit=50)) == 2

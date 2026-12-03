import json

import pytest
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.agents.factories import AgentFactory
from apps.dispatches._dispatch_helpers import agent_with_webhook
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import dispatch_to_agent
from apps.mcp._mcp_helpers import FakeAgent, agent_session, workspace_session
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import list_deliveries
from apps.mcp.tools.base import ToolError
from apps.tasks.factories import TaskFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestListDeliveries:
    def test_lists_only_the_callers_deliveries_newest_first(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        task = TaskFactory.create()
        me, other = agent_with_webhook(task), agent_with_webhook(task)
        assigned = dispatch_to_agent.execute(me.id, DispatchEvent.TASK_ASSIGNED, task.id)
        test = dispatch_to_agent.execute(me.id, DispatchEvent.TEST, None)
        dispatch_to_agent.execute(other.id, DispatchEvent.TASK_ASSIGNED, task.id)
        caller = FakeAgent(id=me.id, workspace_id=me.workspace_id)

        result = list_deliveries.TOOL.handler(agent_session(caller), {})

        deliveries = result["deliveries"]
        assert [d["dispatch_id"] for d in deliveries] == [str(test), str(assigned)]
        assert deliveries[1] == {
            "dispatch_id": str(assigned),
            "event": "task.assigned",
            "task_id": task.id,
            "status": "pending",
            "attempts": 0,
            "last_status_code": None,
            "last_error": "",
            "created_at": deliveries[1]["created_at"],
            "next_attempt_at": None,
            "delivered_at": None,
        }
        assert deliveries[1]["created_at"].endswith("+00:00")

    def test_filters_by_task_and_caps_with_limit(self) -> None:
        task = TaskFactory.create()
        me = agent_with_webhook(task)
        for _ in range(3):
            dispatch_to_agent.execute(me.id, DispatchEvent.TASK_ASSIGNED, task.id)
        dispatch_to_agent.execute(me.id, DispatchEvent.TEST, None)
        caller = FakeAgent(id=me.id, workspace_id=me.workspace_id)

        result = list_deliveries.TOOL.handler(
            agent_session(caller), {"task_id": task.id, "limit": 2}
        )

        assert [d["task_id"] for d in result["deliveries"]] == [task.id, task.id]

    def test_never_reports_the_webhook_authorization(self) -> None:
        task = TaskFactory.create()
        me = agent_with_webhook(task)
        bearer = "Bearer grok-" + "t" * 32  # pragma: allowlist secret
        type(me).objects.filter(pk=me.pk).update(webhook_authorization=bearer)
        dispatch_to_agent.execute(me.id, DispatchEvent.TASK_ASSIGNED, task.id)
        caller = FakeAgent(id=me.id, workspace_id=me.workspace_id)

        result = list_deliveries.TOOL.handler(agent_session(caller), {})

        assert len(result["deliveries"]) == 1
        assert "grok-" not in json.dumps(result)

    def test_a_workspace_token_lists_the_deliveries_of_the_agent_it_names(self) -> None:
        task = TaskFactory.create()
        coder, other = agent_with_webhook(task), agent_with_webhook(task)
        assigned = dispatch_to_agent.execute(coder.id, DispatchEvent.TASK_ASSIGNED, task.id)
        dispatch_to_agent.execute(other.id, DispatchEvent.TEST, None)

        result = list_deliveries.TOOL.handler(
            workspace_session(coder.workspace_id), {"agent_id": coder.id}
        )

        assert [(d["dispatch_id"], d["task_id"]) for d in result["deliveries"]] == [
            (str(assigned), task.id)
        ]

    def test_a_workspace_token_must_name_an_agent(self) -> None:
        # A workspace token names no agent, so there is no "your" to list.
        with pytest.raises(ToolError, match=r"^Give agent_id: a workspace token names no agent"):
            list_deliveries.TOOL.handler(workspace_session(), {})

    def test_never_lists_an_agent_of_another_workspace(self) -> None:
        theirs = agent_with_webhook()
        dispatch_to_agent.execute(theirs.id, DispatchEvent.TEST, None)
        mine = AgentFactory.create()

        with pytest.raises(ToolError) as error:
            list_deliveries.TOOL.handler(
                workspace_session(mine.workspace_id), {"agent_id": theirs.id}
            )

        assert str(error.value) == (
            f"agent_id {theirs.id} is not an agent of your workspace (list_agents)."
        )

    def test_an_agent_token_may_name_another_agent_of_its_workspace(self) -> None:
        task = TaskFactory.create()
        me, coder = agent_with_webhook(task), agent_with_webhook(task)
        dispatch_to_agent.execute(me.id, DispatchEvent.TEST, None)
        theirs = dispatch_to_agent.execute(coder.id, DispatchEvent.TEST, None)
        caller = FakeAgent(id=me.id, workspace_id=me.workspace_id)

        result = list_deliveries.TOOL.handler(agent_session(caller), {"agent_id": coder.id})

        assert [d["dispatch_id"] for d in result["deliveries"]] == [str(theirs)]

    def test_limit_above_100_is_refused_by_the_schema(self) -> None:
        with pytest.raises(InvalidArguments, match="must be at most 100"):
            validate_arguments(list_deliveries.TOOL.input_schema, {"limit": 101})

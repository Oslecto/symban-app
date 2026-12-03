"""The assignment trigger (#27), through the assign_task use case the UI and
the MCP tool share."""

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.dispatches._dispatch_helpers import agent_with_webhook, sent_activity
from apps.dispatches.usecases import list_deliveries
from apps.tasks.domain.timeline import entry_json
from apps.tasks.factories import TaskFactory
from apps.tasks.gateways import assignee_gateway
from apps.tasks.usecases import assign_task, list_activity
from apps.workspaces.factories import MembershipFactory


def _events(agent_id: int) -> list[tuple[str, int | None]]:
    return [(d.event, d.task_id) for d in list_deliveries.execute(agent_id)]


@pytest.mark.integration
@pytest.mark.django_db
class TestTriggerOnAssign:
    def test_a_person_assigning_an_agent_dispatches_once_to_it(self) -> None:
        task = TaskFactory.create()
        agent = agent_with_webhook(task)
        workspace_id = agent.workspace_id
        person = Actor.person(MembershipFactory.create(workspace_id=workspace_id).user_id)

        assign_task.execute(workspace_id, task.id, Actor.agent(agent.id), actor=person)

        assert _events(agent.id) == [("task.assigned", task.id)]

    def test_the_payload_carries_the_assigned_entry(self) -> None:
        task = TaskFactory.create()
        agent = agent_with_webhook(task)
        person = Actor.person(MembershipFactory.create(workspace_id=agent.workspace_id).user_id)

        assign_task.execute(agent.workspace_id, task.id, Actor.agent(agent.id), actor=person)

        [entry] = list_activity.execute(agent.workspace_id, task.id)
        assert sent_activity(agent.id) == [entry_json(entry)]
        assert entry_json(entry)["kind"] == "assigned"

    def test_idempotent_assigning_again_does_not_dispatch_again(self) -> None:
        task = TaskFactory.create()
        agent = agent_with_webhook(task)
        person = Actor.person(MembershipFactory.create(workspace_id=agent.workspace_id).user_id)

        for _ in range(2):
            assign_task.execute(agent.workspace_id, task.id, Actor.agent(agent.id), actor=person)

        assert _events(agent.id) == [("task.assigned", task.id)]

    def test_an_agent_assigning_itself_is_not_triggered(self) -> None:
        task = TaskFactory.create()
        agent = agent_with_webhook(task)

        assign_task.execute(
            agent.workspace_id, task.id, Actor.agent(agent.id), actor=Actor.agent(agent.id)
        )

        assert _events(agent.id) == []

    def test_an_agent_assigning_another_agent_triggers_the_other(self) -> None:
        task = TaskFactory.create()
        coder, reviewer = agent_with_webhook(task), agent_with_webhook(task)

        assign_task.execute(
            coder.workspace_id, task.id, Actor.agent(reviewer.id), actor=Actor.agent(coder.id)
        )

        assert (_events(reviewer.id), _events(coder.id)) == ([("task.assigned", task.id)], [])

    def test_assigning_a_person_dispatches_nothing(self) -> None:
        task = TaskFactory.create()
        agent = AgentFactory.create(workspace=task.column.board.workspace)
        person = Actor.person(MembershipFactory.create(workspace_id=agent.workspace_id).user_id)

        assign_task.execute(agent.workspace_id, task.id, person, actor=person)

        assert _events(agent.id) == []

    def test_assigning_an_agent_without_a_webhook_queues_nothing_and_no_error(self) -> None:
        # No webhook is normal: the agent reads its work over MCP. Queuing a
        # delivery that can only fail would put it in error on the task.
        task = TaskFactory.create()
        agent = AgentFactory.create(workspace=task.column.board.workspace)
        person = Actor.person(MembershipFactory.create(workspace_id=agent.workspace_id).user_id)

        assign_task.execute(agent.workspace_id, task.id, Actor.agent(agent.id), actor=person)

        assert _events(agent.id) == []
        row = assignee_gateway.find_assignee(task.id, Actor.agent(agent.id))
        assert row is not None
        assert row.agent_status == "none"

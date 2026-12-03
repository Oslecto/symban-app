from typing import Any

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.oauth.factories import oauth_connection
from apps.tasks.factories import TaskAssigneeFactory
from apps.tasks.gateways import assignee_gateway
from apps.workspaces.factories import UserFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestFindAssignee:
    def test_loads_the_connection_of_the_status_with_its_person(
        self,
        django_assert_num_queries: Any,  # pytest-django fixture, untyped
    ) -> None:
        # K240.2 (Review of K240.1): unassigning names the row as the card
        # does, "via" included, with no query per relation.
        agent = AgentFactory.create()
        row = TaskAssigneeFactory.create(agent=agent)
        workspace_id = row.task.column.board.workspace_id
        connection = oauth_connection(workspace_id, UserFactory.create(first_name="Rita").pk)
        row.agent_status_via = connection
        row.save()

        with django_assert_num_queries(1):
            found = assignee_gateway.find_assignee(row.task_id, Actor.agent(agent.pk))
            assert found is not None
            assert found.agent_status_via is not None
            assert found.agent_status_via.created_by is not None
            name = found.agent_status_via.created_by.first_name

        assert name == "Rita"


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentIdsByTask:
    def test_maps_each_task_to_its_agents_leaving_people_and_other_tasks_out(self) -> None:
        first = TaskAssigneeFactory.create(agent=AgentFactory.create())
        task = first.task
        second = TaskAssigneeFactory.create(task=task, agent=AgentFactory.create())
        TaskAssigneeFactory.create(task=task, person=UserFactory.create())
        alone = TaskAssigneeFactory.create(person=UserFactory.create()).task
        TaskAssigneeFactory.create(agent=AgentFactory.create())

        assert assignee_gateway.agent_ids_by_task([task.pk, alone.pk]) == {
            task.pk: frozenset({first.agent_id, second.agent_id})
        }

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.board_build import FirstCard
from apps.boards.usecases import get_first_agent_card
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.factories import TaskFactory
from apps.tasks.gateways import activity_gateway
from apps.workspaces.factories import UserFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestGetFirstAgentCard:
    def test_is_the_card_of_the_boards_first_agent_entry(self) -> None:
        task = TaskFactory.create(title="First lead")
        workspace_id = task.board.workspace_id
        agent = AgentFactory.create(workspace=task.board.workspace)
        activity_gateway.record(
            task.id, ActivityKind.CREATED, Actor.person(UserFactory.create().id)
        )
        activity_gateway.record(task.id, ActivityKind.COMMENT, Actor.agent(agent.id))
        later = TaskFactory.create(column=task.column)
        activity_gateway.record(later.id, ActivityKind.COMMENT, Actor.agent(agent.id))

        card = get_first_agent_card.execute(workspace_id, task.board_id)

        assert card == FirstCard(task_id=task.pk, key=task.key, title="First lead")

    def test_is_none_until_an_agent_writes_on_the_board(self) -> None:
        task = TaskFactory.create()
        activity_gateway.record(
            task.id, ActivityKind.CREATED, Actor.person(UserFactory.create().id)
        )

        assert get_first_agent_card.execute(task.board.workspace_id, task.board_id) is None

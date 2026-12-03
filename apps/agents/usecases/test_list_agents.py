import pytest

from apps.agents.factories import AgentFactory
from apps.agents.usecases import list_agents
from apps.boards.factories import BoardFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestListAgents:
    def test_within_keeps_only_the_boards_the_caller_reaches(self) -> None:
        # K395.2: agents of a board out of reach are not listed.
        sales = BoardFactory.create()
        ops = BoardFactory.create(workspace=sales.workspace)
        seller = AgentFactory.create(board=sales, name="Seller")
        AgentFactory.create(board=ops, name="Operator")

        listed = list_agents.execute(sales.workspace_id, within={sales.id})

        assert listed == [seller]

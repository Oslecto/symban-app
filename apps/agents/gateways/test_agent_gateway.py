from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction

from apps.agents.domain.entities import AgentColor
from apps.agents.domain.exceptions import AgentNameAlreadyTaken, AgentNotFound
from apps.agents.gateways import agent_gateway
from apps.boards.factories import BoardFactory
from apps.workspaces.factories import WorkspaceFactory

if TYPE_CHECKING:
    from apps.boards.models import Board


def _board() -> "Board":
    return BoardFactory.create()


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateAgent:
    def test_keeps_the_outer_transaction_usable_after_a_duplicate(self) -> None:
        board = _board()
        with transaction.atomic():
            agent_gateway.create_agent(board.workspace_id, board.id, "Coder", AgentColor.INDIGO)
            with pytest.raises(AgentNameAlreadyTaken):
                agent_gateway.create_agent(board.workspace_id, board.id, "coder", AgentColor.INDIGO)
            reviewer = agent_gateway.create_agent(
                board.workspace_id, board.id, "Reviewer", AgentColor.VIOLET
            )

        assert reviewer.pk is not None

    def test_the_same_name_may_live_on_another_board_of_the_workspace(self) -> None:
        # K57.3: names are unique per board; the board tells them apart.
        board = _board()
        other = BoardFactory.create(workspace=board.workspace)
        first = agent_gateway.create_agent(board.workspace_id, board.id, "Coder", AgentColor.INDIGO)

        second = agent_gateway.create_agent(
            board.workspace_id, other.id, "CODER", AgentColor.INDIGO
        )

        assert (first.board_id, second.board_id) == (board.id, other.id)

    def test_a_board_of_another_workspace_is_refused_by_the_database(self) -> None:
        # K57.3: the agent's board must be of the agent's workspace, a rule
        # the database keeps (composite foreign key), not only this gateway.
        board = _board()
        foreign = _board()

        with pytest.raises(IntegrityError, match="agent_board_in_its_workspace"):
            agent_gateway.create_agent(board.workspace_id, foreign.id, "Coder", AgentColor.BLUE)

    def test_stores_the_board(self) -> None:
        board = _board()

        agent = agent_gateway.create_agent(board.workspace_id, board.id, "Coder", AgentColor.BLUE)

        stored = agent_gateway.find_agent(agent.id)
        assert stored is not None
        assert (stored.workspace_id, stored.board_id) == (board.workspace_id, board.id)


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateAgent:
    def test_sets_only_the_given_fields(self) -> None:
        board = _board()
        agent = agent_gateway.create_agent(board.workspace_id, board.id, "Coder", AgentColor.INDIGO)

        agent_gateway.update_agent(agent.pk, name=None, color=AgentColor.PINK)

        agent.refresh_from_db()
        assert (agent.name, agent.color) == ("Coder", "pink")

    def test_a_taken_name_keeps_the_outer_transaction_usable(self) -> None:
        board = _board()
        with transaction.atomic():
            agent_gateway.create_agent(board.workspace_id, board.id, "Coder", AgentColor.INDIGO)
            other = agent_gateway.create_agent(
                board.workspace_id, board.id, "Reviewer", AgentColor.VIOLET
            )
            with pytest.raises(AgentNameAlreadyTaken):
                agent_gateway.update_agent(other.pk, name="CODER", color=None)
            agent_gateway.update_agent(other.pk, name="Tester", color=None)

        other.refresh_from_db()
        assert other.name == "Tester"

    def test_sets_and_clears_the_image(self) -> None:
        board = _board()
        agent = agent_gateway.create_agent(board.workspace_id, board.id, "Coder", AgentColor.INDIGO)
        image_id = uuid4()

        agent_gateway.set_image(agent.pk, image_id)
        agent.refresh_from_db()
        assert agent.image_id == image_id

        agent_gateway.set_image(agent.pk, None)
        agent.refresh_from_db()
        assert agent.image_id is None


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentRevision:
    def test_starts_at_0_and_counts_each_bump(self) -> None:
        board = _board()
        agent = agent_gateway.create_agent(board.workspace_id, board.id, "Coder", AgentColor.INDIGO)

        bumps = [agent_gateway.bump_revision(agent.id) for _ in range(2)]

        assert (agent.revision, bumps) == (0, [1, 2])
        stored = agent_gateway.find_agent(agent.id)
        assert stored is not None
        assert stored.revision == 2


@pytest.mark.integration
@pytest.mark.django_db
class TestGetAgent:
    def test_returns_the_agent_of_the_workspace(self) -> None:
        board = _board()
        coder = agent_gateway.create_agent(board.workspace_id, board.id, "Coder", AgentColor.INDIGO)

        assert agent_gateway.get_agent(board.workspace_id, coder.id) == coder

    def test_an_agent_of_another_workspace_is_not_found(self) -> None:
        board = _board()
        coder = agent_gateway.create_agent(board.workspace_id, board.id, "Coder", AgentColor.BLUE)

        with pytest.raises(AgentNotFound):
            agent_gateway.get_agent(WorkspaceFactory.create().id, coder.id)

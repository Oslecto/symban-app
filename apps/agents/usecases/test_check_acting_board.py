import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import (
    ActingAgentOnAnotherBoard,
    ActingIntegrationOnAnotherBoard,
    AgentNotFound,
)
from apps.agents.factories import AgentFactory
from apps.agents.usecases import check_acting_board
from apps.boards._archive_helpers import archive_board, unarchive_board
from apps.boards.domain.exceptions import BoardArchived
from apps.boards.factories import BoardFactory
from apps.integrations.domain.exceptions import IntegrationNotFound
from apps.integrations.factories import IntegrationFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestCheckActingBoard:
    def test_accepts_an_agent_of_that_board(self) -> None:
        board = BoardFactory.create()
        agent = AgentFactory.create(board=board)

        check_acting_board.execute(Actor.agent(agent.id), board.id)  # Does not raise.

    def test_refuses_an_agent_of_another_board_naming_both(self) -> None:
        home = BoardFactory.create(name="Kanban IA")
        other = BoardFactory.create(workspace=home.workspace, name="Security")
        agent = AgentFactory.create(board=home)

        with pytest.raises(ActingAgentOnAnotherBoard) as caught:
            check_acting_board.execute(Actor.agent(agent.id), other.id)

        assert str(caught.value) == (
            f'as_agent {agent.id} belongs to board "Kanban IA" (board_id={home.id}), '
            f"not to board_id={other.id}, where this write acts. Act as an agent of "
            f"that board (list_agents with board_id={other.id})."
        )

    def test_accepts_an_integration_on_its_own_board(self) -> None:
        integration = IntegrationFactory.create()

        check_acting_board.execute(Actor.integration(integration.pk), integration.board_id)

    def test_refuses_an_integration_on_another_board(self) -> None:
        # K134.2, ADR-002: an integration acts only on its own board.
        integration = IntegrationFactory.create(name="Sentry")
        other = BoardFactory.create(workspace=integration.board.workspace)

        with pytest.raises(ActingIntegrationOnAnotherBoard) as caught:
            check_acting_board.execute(Actor.integration(integration.pk), other.id)

        assert str(caught.value) == (
            f'Integration "Sentry" belongs to board_id={integration.board_id}, '
            f"not to board_id={other.id}."
        )

    def test_raises_for_an_unknown_integration(self) -> None:
        board = BoardFactory.create()

        with pytest.raises(IntegrationNotFound):
            check_acting_board.execute(Actor.integration(999_999), board.id)

    def test_accepts_a_person_on_any_board(self) -> None:
        # People are not per board (K57, out of scope): the UI never refuses.
        board = BoardFactory.create()

        check_acting_board.execute(Actor.person(1), board.id)  # Does not raise.

    def test_accepts_no_actor(self) -> None:
        # Board use cases called without an actor (older UI paths) act as nobody.
        board = BoardFactory.create()

        check_acting_board.execute(None, board.id)  # Does not raise.

    def test_raises_for_an_unknown_agent(self) -> None:
        board = BoardFactory.create()

        with pytest.raises(AgentNotFound):
            check_acting_board.execute(Actor.agent(999_999), board.id)


def _archived_board_with_agent() -> tuple[int, int]:
    """(board id, agent id): an archived board and one of its own agents."""
    board = BoardFactory.create()
    agent = AgentFactory.create(board=board)
    archive_board(board.id)
    return board.id, agent.id


@pytest.mark.integration
@pytest.mark.django_db
class TestArchivedBoard:
    """K157.4: no write lands on an archived board, whoever acts."""

    def test_refuses_an_agent_of_that_board(self) -> None:
        board_id, agent_id = _archived_board_with_agent()

        with pytest.raises(BoardArchived) as caught:
            check_acting_board.execute(Actor.agent(agent_id), board_id)

        assert str(caught.value) == "This board is archived. Unarchive it first."

    def test_refuses_an_integration_of_that_board(self) -> None:
        integration = IntegrationFactory.create()
        archive_board(integration.board_id)

        with pytest.raises(BoardArchived):
            check_acting_board.execute(Actor.integration(integration.pk), integration.board_id)

    @pytest.mark.parametrize("actor", [Actor.person(1), None])
    def test_refuses_a_person_and_no_actor(self, actor: Actor | None) -> None:
        board_id, _ = _archived_board_with_agent()

        with pytest.raises(BoardArchived):
            check_acting_board.execute(actor, board_id)

    def test_an_agent_of_another_board_hears_about_its_board_first(self) -> None:
        # Who may act is checked before the board's state: the agent learns
        # it is on the wrong board, not that a board it cannot use is archived.
        board_id, _ = _archived_board_with_agent()
        outsider = AgentFactory.create()

        with pytest.raises(ActingAgentOnAnotherBoard):
            check_acting_board.execute(Actor.agent(outsider.id), board_id)

    def test_accepts_writes_again_once_unarchived(self) -> None:
        board_id, agent_id = _archived_board_with_agent()
        unarchive_board(board_id)

        check_acting_board.execute(Actor.agent(agent_id), board_id)  # Does not raise.

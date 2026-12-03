from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import (
    ActingAgentOnAnotherBoard,
    ActingIntegrationOnAnotherBoard,
    AgentNotFound,
)
from apps.agents.gateways import agent_gateway
from apps.boards.domain.exceptions import BoardArchived
from apps.boards.gateways import board_gateway
from apps.integrations.domain.exceptions import IntegrationNotFound
from apps.integrations.gateways import integration_gateway


def execute(actor: Actor | None, board_id: int) -> None:
    """The one rule of K57.4: a write on a board (its columns, tasks,
    approvals, playbook, or the roles of its agents) acts as an agent of that
    board, since an agent follows its own board's playbook. Every such use
    case calls it once it knows the board, inside its transaction and after
    claiming its event, so a refusal rolls the claim back and a replay still
    answers with the first result.

    An integration acts only on its own board (ADR-002, K134.2). People are
    not per board (K57, out of scope), and a call without an actor names
    nobody: both pass. Workspace writes (create_board,
    create_agent) do not call it.

    Raises AgentNotFound for an agent that does not exist, or
    ActingAgentOnAnotherBoard, which tools report as a non-transient
    error: nothing changed, and retrying as the same agent fails the same way.
    For an integration, IntegrationNotFound or ActingIntegrationOnAnotherBoard.

    Then, for every actor, BoardArchived on an archived board (K157.4): no
    write lands there, and its tools report it as a non-transient error.
    Unarchiving (K157.5) is the one write an archived board takes: that path
    calls `check_actor` instead, so who acts is still checked.
    """
    check_actor(actor, board_id)
    if board_gateway.is_archived(board_id):
        raise BoardArchived(board_id)


def check_actor(actor: Actor | None, board_id: int) -> None:
    """The K57.4 half of `execute`: whether `actor` may write on the board,
    whatever the board's state."""
    if actor is not None and actor.is_integration:
        _check_integration(actor.id, board_id)
        return
    if actor is None or not actor.is_agent:
        return
    # The adapter resolved the actor in the caller's workspace already
    # (MCP: as_agent), and board ids are global: no workspace needed.
    agent = agent_gateway.find_agent(actor.id)
    if agent is None:
        raise AgentNotFound()
    if agent.board_id != board_id:
        raise ActingAgentOnAnotherBoard(agent.id, agent.board.name, agent.board_id, board_id)


def _check_integration(integration_id: int, board_id: int) -> None:
    integration = integration_gateway.find_integration(integration_id)
    if integration is None:
        raise IntegrationNotFound(integration_id)
    if integration.board_id != board_id:
        raise ActingIntegrationOnAnotherBoard(integration.name, integration.board_id, board_id)

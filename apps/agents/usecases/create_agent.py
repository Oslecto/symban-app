from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.entities import AgentData
from apps.agents.domain.exceptions import AgentNeedsABoard
from apps.agents.domain.validators import normalize_agent_name, validate_agent_color
from apps.agents.gateways import agent_gateway, event_gateway
from apps.boards.domain.exceptions import BoardArchived
from apps.boards.gateways import board_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.credentials import AuthContext
    from apps.agents.domain.events import KeyedEvent
    from apps.agents.models import Agent


@user_action("create_agent")
def execute(
    workspace_id: int,
    data: AgentData,
    event: "KeyedEvent | None" = None,
    *,
    actor: Actor | None = None,
    credential: "AuthContext | None" = None,
    board_id: int | None = None,
) -> "Agent":
    """Create an agent in a workspace.

    People (agents page) and agents (MCP `create_agent`, ADR-001 approval #6)
    both reach it. It creates no MCP token and no webhook: those stay
    UI-only (ADR-001, Exceptions), so the agent is usable at once for
    assignment and `as_agent`, and a person adds credentials later. It
    changes no task, so it writes no timeline entry; an audit entry is #100.

    `event` is set by the MCP `create_agent` tool: the (agent, event_id),
    or (workspace token, event_id) for a call without as_agent (K65), is
    recorded before the agent, in the same transaction, and a replay answers
    with the agent the first call created (CLAUDE.md, "Idempotency"). A call
    that fails rolls the record back, so the caller can retry with the same
    id. The UI passes no event.

    The new agent is published as `agent.created` to the workspace webhook
    (K31.5.2), naming `actor`: the person on the agents page, or the
    `as_agent` of the MCP tool, or none: a workspace token's call without
    as_agent, whose event names `credential` instead (K65). A replay
    publishes nothing: the change was
    published, in the same transaction, by the call that created the agent.

    The agent goes on `board_id` (K57.3: the agents page's tab, or the
    tool's argument). Without one: the board of `actor` when an agent acts
    (an agent creates its peers on its own board), else the workspace's
    oldest board.

    Raises InvalidAgentName, InvalidAgentColor, BoardNotFound for a board
    of another workspace, BoardArchived for an archived board (K157.5), AgentNeedsABoard in a workspace without boards,
    or AgentNameAlreadyTaken for a name already used on that board,
    ignoring case.
    """
    name = normalize_agent_name(data.name)
    color = validate_agent_color(data.color)
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "create_agent"):
            return agent_gateway.get_agent(
                workspace_id, event_gateway.get_result(event)["agent_id"]
            )
        target = _board_id(workspace_id, board_id, actor)
        if board_gateway.is_archived(target):
            raise BoardArchived(target)
        agent = agent_gateway.create_agent(workspace_id, target, name, color)
        if event is not None:
            event_gateway.save_result(event, {"agent_id": agent.id})
        publish_change.execute(
            actor,
            DispatchEvent.AGENT_CREATED,
            workspace_id,
            Subject(kind=SubjectKind.AGENT, id=agent.pk, name=agent.name),
            revision=agent.revision,
            details={"color": agent.color},
            hint=McpHint(tool="list_agents", arguments={}),
            credential=credential,
        )
        return agent


def _board_id(workspace_id: int, board_id: int | None, actor: Actor | None) -> int:
    """Where the new agent goes; see execute. Raises BoardNotFound or
    AgentNeedsABoard."""
    if board_id is not None:
        return board_gateway.get_board(workspace_id, board_id).id
    if actor is not None and actor.is_agent:
        return agent_gateway.get_agent(workspace_id, actor.id).board_id
    board = board_gateway.oldest_board(workspace_id)
    if board is None:
        raise AgentNeedsABoard()
    return board.id

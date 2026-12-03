from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.gateways import agent_gateway, event_gateway
from apps.agents.usecases import check_acting_board
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.events import AgentEvent
    from apps.agents.models import Agent


@dataclass(frozen=True)
class RestoredAgent:
    """The agent after a restore call; `changed` False when it already was
    active."""

    agent: "Agent"
    changed: bool


@user_action("unarchive_agent")
def execute(
    workspace_id: int,
    agent_id: int,
    *,
    actor: Actor,
    event: "AgentEvent | None" = None,
) -> RestoredAgent:
    """Restore an archived agent (K109): it is back in the lists, can be
    assigned and act, and its token authenticates again. Nothing archiving
    released comes back: no task is reassigned, no request reopened.

    Who may restore, the compare and set and `event` work as in
    archive_agent (an archived agent cannot act, so none restores itself).
    A restore that changes something publishes `agent.unarchived`.

    Raises AgentNotFound or ActingAgentOnAnotherBoard.
    """
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "unarchive_agent"):
            first = event_gateway.get_result(event)
            return RestoredAgent(
                agent=agent_gateway.get_agent(workspace_id, first["agent_id"]),
                changed=first["changed"],
            )
        agent = agent_gateway.lock_agent(workspace_id, agent_id)
        if agent is None:
            raise AgentNotFound()
        check_acting_board.execute(actor, agent.board_id)
        changed = agent_gateway.unarchive(agent_id)
        if changed:
            _publish(workspace_id, agent, actor)
        if event is not None:
            event_gateway.save_result(event, {"agent_id": agent_id, "changed": changed})
        return RestoredAgent(agent=agent_gateway.get_agent(workspace_id, agent_id), changed=changed)


def _publish(workspace_id: int, agent: "Agent", actor: Actor) -> None:
    publish_change.execute(
        actor,
        DispatchEvent.AGENT_UNARCHIVED,
        workspace_id,
        Subject(kind=SubjectKind.AGENT, id=agent.pk, name=agent.name),
        revision=agent_gateway.bump_revision(agent.pk),
        details={},
        hint=McpHint(tool="list_agents", arguments={}),
    )

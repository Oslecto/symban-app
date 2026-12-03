"""K210: card_written, one event per write on a card. The tasks use cases
that write a card (create, move, update, comment, agent status, assign)
call it right after their timeline entry, in their transaction: a write
that rolls back takes its event along, and a replayed event_id returns
before the entry, so it sends nothing again."""

from django.utils.timezone import now

from apps.agents.domain.actors import Actor
from apps.agents.gateways import agent_gateway
from apps.analytics.domain.card_writes import CardAction, CardWrite, card_written_event
from apps.analytics.domain.milestones import MilestoneKind
from apps.analytics.gateways import amplitude_gateway, milestone_gateway
from apps.analytics.usecases import _workspace_group
from apps.analytics.usecases._attribution import person_for_agent, person_for_integration
from apps.boards.gateways import board_gateway
from apps.integrations.domain.entities import Preset
from apps.integrations.gateways import integration_gateway
from apps.lifecycle.domain.onboarding import OnboardingKind
from apps.lifecycle.usecases import record_milestone_event
from apps.workspaces.gateways import membership_gateway
from core import request_credential


def execute(
    workspace_id: int, board_id: int, task_id: int, action: CardAction, actor: Actor
) -> None:
    """Call inside the writing use case's transaction. The workspace's
    first agent write is claimed with analytics off too, as K209's
    milestones are: turning the key on later must not count an old
    workspace as new. The names (K261) are read here, with analytics on
    only, and kept in the outbox row: the event says what they were when
    the card was written, not when it is sent. The claim's winner also
    announces the workspace's first card to the onboarding integration
    (K326.6)."""
    first = actor.is_agent and _claim_first_agent_write(workspace_id)
    if first:
        record_milestone_event.execute(workspace_id, OnboardingKind.FIRST_CARD, now())
    if not amplitude_gateway.is_configured():
        return
    workspace_name = membership_gateway.workspace_name(workspace_id)
    write = CardWrite(
        workspace_id=workspace_id,
        board_id=board_id,
        task_id=task_id,
        action=action,
        actor=actor,
        workspace_name=workspace_name,
        board_name=board_gateway.get_board(workspace_id, board_id).name,
        agent_name=agent_gateway.get_agent(workspace_id, actor.id).name if actor.is_agent else "",
        person_id=_person_behind(actor, workspace_id),
        email=actor.is_integration and _is_email(actor.id),
        first_agent_write=first,
    )
    _workspace_group.record(card_written_event(write, now()), workspace_id, workspace_name)


def _claim_first_agent_write(workspace_id: int) -> bool:
    """One indexed lookup on the common path (the workspace's agents wrote
    before); the unique constraint makes one concurrent claim win."""
    kind = MilestoneKind.WORKSPACE_FIRST_AGENT_WRITE
    return not milestone_gateway.reached(kind, workspace_id) and milestone_gateway.claim(
        kind, workspace_id
    )


def _person_behind(actor: Actor, workspace_id: int) -> int | None:
    """The person an agent's or an integration's write counts under
    (_attribution); None for a person, who counts as themselves."""
    if actor.is_integration:
        return person_for_integration(workspace_id)
    if not actor.is_agent:
        return None
    auth = request_credential.current()
    return person_for_agent(auth.person_id if auth is not None else None, workspace_id)


def _is_email(integration_id: int) -> bool:
    integration = integration_gateway.find_integration(integration_id)
    return integration is not None and integration.preset == Preset.EMAIL

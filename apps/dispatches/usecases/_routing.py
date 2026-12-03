"""Shared by the use cases that publish to a workspace webhook: who gets
an event, and who it says did it."""

from collections.abc import Callable
from typing import TYPE_CHECKING

from apps.agents.domain.actors import Actor, ActorKind
from apps.agents.gateways import agent_gateway
from apps.dispatches.domain.payloads import Payload
from apps.dispatches.domain.triggers import manager_is_actor
from apps.dispatches.gateways import workspace_webhook_gateway
from apps.integrations.gateways import integration_gateway
from apps.workspaces.domain.people import build_person
from apps.workspaces.gateways import person_gateway

if TYPE_CHECKING:
    from apps.dispatches.models import WorkspaceWebhook


def manager_webhook(workspace_id: int, actor: Actor | None) -> "WorkspaceWebhook | None":
    """The workspace's webhook when it is on and the manager is not the
    actor: telling the manager about its own action would only echo it
    back (and could loop)."""
    subscription = workspace_webhook_gateway.find_enabled(workspace_id)
    if subscription is None:
        return None
    if actor is not None and manager_is_actor(actor, subscription.manager_agent_id):
        return None
    return subscription


def actor_json(actor: Actor | None) -> Payload | None:
    """The actor as a timeline entry names its author (entry_json), or None
    when unknown: no actor given, or the person, agent or integration is
    gone."""
    if actor is None:
        return None
    name = NAME_LOOKUPS[actor.kind](actor.id)
    if name is None:
        return None
    return {"kind": actor.kind.value, "id": actor.id, "name": name}


def _person_name(user_id: int) -> str | None:
    user = person_gateway.find_person(user_id)
    if user is None:
        return None
    return build_person(user.pk, user.first_name, user.last_name, user.username).display_name


def _agent_name(agent_id: int) -> str | None:
    agent = agent_gateway.find_agent(agent_id)
    return None if agent is None else agent.name


def _integration_name(integration_id: int) -> str | None:
    integration = integration_gateway.find_integration(integration_id)
    return None if integration is None else integration.name


# Each kind looked up in its own table (K134.2 review: an integration read
# as a person would publish some user's name). A kind missing here is a
# KeyError, never a guess; test_workspace_routing pins it to ActorKind.
NAME_LOOKUPS: dict[ActorKind, Callable[[int], str | None]] = {
    ActorKind.PERSON: _person_name,
    ActorKind.AGENT: _agent_name,
    ActorKind.INTEGRATION: _integration_name,
}

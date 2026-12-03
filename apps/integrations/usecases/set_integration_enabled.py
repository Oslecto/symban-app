from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.integrations.gateways import integration_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.events import AgentEvent
    from apps.integrations.models import Integration


@dataclass(frozen=True)
class SwitchedIntegration:
    """The integration after the switch, and whether it moved."""

    integration: "Integration"
    changed: bool


@user_action("set_integration_enabled")
def execute(
    workspace_id: int,
    integration_id: int,
    enabled: bool,
    event: "AgentEvent | None" = None,
    *,
    actor: Actor,
) -> SwitchedIntegration:
    """Turn an integration on or off. Off, it accepts no delivery (K134.3);
    on, it accepts them once it has a secret. Mirror state: the state it
    already has is no change. A person may switch any integration of the
    workspace; an agent only those of its board.

    `event` (MCP) is claimed before the change, in the same transaction; a
    replay answers with the first call's result and changes nothing.

    Raises IntegrationNotFound (also another workspace's) or
    ActingAgentOnAnotherBoard.
    """
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "set_integration_enabled"):
            first = event_gateway.get_result(event)
            return SwitchedIntegration(
                integration_gateway.get_integration(workspace_id, first["integration_id"]),
                first["changed"],
            )
        integration = integration_gateway.lock_integration(workspace_id, integration_id)
        check_acting_board.execute(actor, integration.board_id)
        changed = integration.enabled != enabled
        if changed:
            integration_gateway.set_enabled(integration_id, enabled)
        if event is not None:
            event_gateway.save_result(event, {"integration_id": integration_id, "changed": changed})
        return SwitchedIntegration(
            integration_gateway.get_integration(workspace_id, integration_id), changed
        )

import secrets
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.gateways import column_gateway
from apps.integrations.domain.email import DEFAULT_EMAIL
from apps.integrations.domain.entities import PRESET_MAPPINGS, PUBLIC_ID_PREFIX, Preset
from apps.integrations.domain.public_form import DEFAULT_FORM
from apps.integrations.domain.rules import PRESET_EVENTS
from apps.integrations.domain.validators import normalize_integration_name, parse_preset
from apps.integrations.gateways import integration_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.events import AgentEvent
    from apps.integrations.models import Integration


@user_action("create_integration")
def execute(
    workspace_id: int,
    column_id: int,
    name: str,
    preset: str,
    event: "AgentEvent | None" = None,
    *,
    actor: Actor,
) -> "Integration":
    """Create an integration (ADR-002) whose deliveries become tasks in
    `column_id`, on that column's board, with the preset's mapping and
    action rules (K134.4).

    It starts on but with no secret ("Needs secret"): the secret is set
    only from the UI (ADR-001, "Integration secrets"), so it accepts no
    delivery yet. A public form (`form`, K135) needs no secret and starts
    with the generic request form (public_form.DEFAULT_FORM). An email
    integration (`email`, K136) starts with no address ("Needs address":
    a person gives it one in the UI, its credential) and takes nobody's
    email until senders are allowed (email.DEFAULT_EMAIL). Its public_id,
    the URL's only identifier, is random.

    A person may create one on any board of the workspace; an agent only on
    its own board (check_acting_board). It changes no task, so it writes no
    timeline entry (the off-task audit is #100).

    `event` (MCP) is claimed before the change, in the same transaction; a
    replay answers with the integration the first call created. A call that
    fails rolls the claim back, so a retry may reuse the id.

    Raises InvalidIntegrationName, UnknownPreset, ColumnNotFound (also a
    column of another workspace), ActingAgentOnAnotherBoard or
    IntegrationNameAlreadyTaken (ignoring case, per board).
    """
    normalized = normalize_integration_name(name)
    parsed = parse_preset(preset)
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "create_integration"):
            first = event_gateway.get_result(event)["integration_id"]
            return integration_gateway.get_integration(workspace_id, first)
        column = column_gateway.find_column(workspace_id, column_id)
        if column is None:
            raise ColumnNotFound()
        check_acting_board.execute(actor, column.board_id)
        integration = integration_gateway.create_integration(
            board_id=column.board_id,
            column_id=column.pk,
            name=normalized,
            preset=parsed,
            public_id=PUBLIC_ID_PREFIX + secrets.token_urlsafe(16),
            mapping=PRESET_MAPPINGS[parsed],
            action_rules=dict(PRESET_EVENTS[parsed].default_rules),
            form=DEFAULT_FORM if parsed is Preset.FORM else None,
            email=DEFAULT_EMAIL if parsed is Preset.EMAIL else None,
        )
        if event is not None:
            event_gateway.save_result(event, {"integration_id": integration.pk})
        return integration_gateway.get_integration(workspace_id, integration.pk)

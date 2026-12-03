import secrets

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import require_person
from apps.integrations.domain.email import (
    ADDRESS_ALPHABET,
    ADDRESS_TOKEN_LENGTH,
    email_address,
)
from apps.integrations.domain.entities import Preset
from apps.integrations.domain.exceptions import NotAnEmailIntegration
from apps.integrations.gateways import integration_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, integration_id: int, *, actor: Actor) -> str:
    """Give an email integration its address, `<slug>-<token>@in.symban.app`,
    or a new one ("Change address", K136): the old address stops working at
    once, with no grace period. Returns the address.

    UI-only (ADR-001, "Integration secrets"): the token is the integration's
    credential, and MCP never issues one; MCP shows the address masked.
    It changes no task, so it writes no timeline entry.

    Raises CredentialsNeedAPerson, NotAnEmailIntegration or
    IntegrationNotFound (also another workspace's).
    """
    require_person(actor)
    token = "".join(secrets.choice(ADDRESS_ALPHABET) for _ in range(ADDRESS_TOKEN_LENGTH))
    with transaction.atomic():
        integration = integration_gateway.lock_integration(workspace_id, integration_id)
        if integration.preset != Preset.EMAIL:
            raise NotAnEmailIntegration()
        integration_gateway.set_address_token(integration_id, token)
    return email_address(integration.name, token)

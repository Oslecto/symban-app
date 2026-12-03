from django.db import transaction
from django.utils.timezone import now

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import require_person
from apps.integrations.domain.entities import Preset
from apps.integrations.domain.exceptions import EmailTakesNoSecret, FormTakesNoSecret
from apps.integrations.domain.validators import normalize_pasted_secret
from apps.integrations.gateways import integration_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, integration_id: int, secret: str, *, actor: Actor) -> None:
    """Use the provider's own signing secret (Sentry's Client Secret) as the
    integration's HMAC key, replacing any secret or token it had (K134.3).

    UI-only (ADR-001, "Integration secrets"). Writes no timeline entry.

    A public form has no secret (K135): FormTakesNoSecret; nor has an
    email integration, whose credential is its address (K136):
    EmailTakesNoSecret.

    Raises CredentialsNeedAPerson, InvalidIntegrationSecret or
    IntegrationNotFound (also another workspace's).
    """
    require_person(actor)
    pasted = normalize_pasted_secret(secret)
    with transaction.atomic():
        integration = integration_gateway.lock_integration(workspace_id, integration_id)
        if integration.preset == Preset.FORM:
            raise FormTakesNoSecret()
        if integration.preset == Preset.EMAIL:
            raise EmailTakesNoSecret()
        integration_gateway.set_hmac_secret(integration_id, pasted, now())

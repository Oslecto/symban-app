import secrets

from django.db import transaction
from django.utils.timezone import now

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import require_person
from apps.integrations.domain.entities import Preset, Verification
from apps.integrations.domain.exceptions import EmailTakesNoSecret, FormTakesNoSecret
from apps.integrations.domain.validators import parse_verification
from apps.integrations.domain.verification import hash_secret, issue_secret
from apps.integrations.gateways import integration_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, integration_id: int, verification: str, *, actor: Actor) -> str:
    """Generate the integration's secret and return it, shown to the person
    once (K134.3): an HMAC key (`hmac`, kept to recompute signatures) or a
    bearer token (`token`, kept only as its hash). Generating again rotates
    it: the old one stops working at once. Either turns "Needs secret" on.

    UI-only (ADR-001, "Integration secrets"): MCP never issues a credential.
    It changes no task, so it writes no timeline entry.

    A public form has no secret (K135): FormTakesNoSecret; nor has an
    email integration, whose credential is its address (K136):
    EmailTakesNoSecret.

    Raises CredentialsNeedAPerson, InvalidVerification or
    IntegrationNotFound (also another workspace's).
    """
    require_person(actor)
    kind = parse_verification(verification)
    raw = issue_secret(secrets.token_urlsafe(32))
    with transaction.atomic():
        integration = integration_gateway.lock_integration(workspace_id, integration_id)
        if integration.preset == Preset.FORM:
            raise FormTakesNoSecret()
        if integration.preset == Preset.EMAIL:
            raise EmailTakesNoSecret()
        if kind is Verification.HMAC:
            integration_gateway.set_hmac_secret(integration_id, raw, now())
        else:
            integration_gateway.set_token_hash(integration_id, hash_secret(raw), now())
    return raw

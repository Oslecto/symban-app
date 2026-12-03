import secrets

from django.db import transaction
from django.views.decorators.debug import sensitive_variables

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import require_person
from apps.agents.domain.webhooks import issue_webhook_secret, normalize_webhook_authorization
from apps.agents.gateways import agent_gateway
from apps.agents.usecases import resolve_webhook_address
from apps.dispatches.domain.exceptions import InvalidManagerAgent
from apps.dispatches.domain.workspace_webhooks import require_https_url
from apps.dispatches.gateways import workspace_webhook_gateway
from core.user_action import user_action


@user_action(ui_only=True)
# Every local here and below is masked in error reports: the Authorization
# value and the secret are copied into several of them (see
# set_agent_webhook, whose rule this follows). Masks only with DEBUG off.
@sensitive_variables()
def execute(
    workspace_id: int,
    manager_agent_id: int | None,
    url: str,
    authorization: str | None = None,
    *,
    actor: Actor,
) -> str | None:
    """Save the workspace webhook (K31.6): its manager agent, its https URL
    and optionally its Authorization header value.

    The first save creates it **off** and issues its signing secret,
    returned so the page can show it once; later saves keep the secret and
    the on/off state (turning it on is set_workspace_webhook_enabled) and
    return None. Mirror state: a replay leaves the same row.

    `authorization` is write-only, as on an agent's webhook (#118): a new
    value replaces the stored one, blank removes it, None keeps it.

    A new URL resets the health: it described the old endpoint.

    The host is resolved and must be public (SSRF); the sender checks it
    again before each delivery. The change is not published as a business
    event (no event exists for it yet). UI-only (ADR-001, Exceptions).

    Raises CredentialsNeedAPerson, InvalidManagerAgent, InvalidWebhookUrl
    or InvalidWebhookAuthorization.
    """
    require_person(actor)
    normalized = require_https_url(url)
    # Validates the rest of the URL (normalize_webhook_url) and its host.
    resolve_webhook_address.execute(normalized)
    header = None if authorization is None else normalize_webhook_authorization(authorization)
    with transaction.atomic():
        # Locked, as archive_agent locks it: a manager is never archived
        # (K109), even when both happen at once.
        manager = (
            None
            if manager_agent_id is None
            else agent_gateway.lock_agent(workspace_id, manager_agent_id)
        )
        if manager is None or manager.archived_at is not None:
            raise InvalidManagerAgent()
        current = workspace_webhook_gateway.lock(workspace_id)
        if current is None:
            new_secret = issue_webhook_secret(secrets.token_urlsafe(32))
            workspace_webhook_gateway.save(
                workspace_id, manager.pk, normalized, new_secret, header or ""
            )
            return new_secret
        workspace_webhook_gateway.save(
            workspace_id,
            manager.pk,
            normalized,
            current.secret,
            current.authorization if header is None else header,
            current.enabled,
        )
        if current.url != normalized:
            workspace_webhook_gateway.reset_health(workspace_id)
    return None

import secrets

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import require_person
from apps.agents.domain.webhooks import issue_webhook_secret
from apps.dispatches.domain.exceptions import NoWorkspaceWebhook
from apps.dispatches.gateways import workspace_webhook_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, *, actor: Actor) -> str:
    """Replace the workspace webhook's signing secret and return the new
    one, shown to the person once (K31.6). Deliveries signed from now on
    use it, so the manager's receiver must be given it. Not published as a
    business event (no event exists for it yet). UI-only (ADR-001,
    Exceptions).

    Raises CredentialsNeedAPerson or NoWorkspaceWebhook.
    """
    require_person(actor)
    secret = issue_webhook_secret(secrets.token_urlsafe(32))
    with transaction.atomic():
        if workspace_webhook_gateway.lock(workspace_id) is None:
            raise NoWorkspaceWebhook()
        workspace_webhook_gateway.set_secret(workspace_id, secret)
    return secret

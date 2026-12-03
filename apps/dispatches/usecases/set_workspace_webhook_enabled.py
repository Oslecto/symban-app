from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import require_person
from apps.dispatches.domain.exceptions import NoWorkspaceWebhook
from apps.dispatches.gateways import workspace_webhook_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, enabled: bool, *, actor: Actor) -> None:
    """Turn routing through the workspace webhook on or off (K31.6).

    On: wake-up events go once, to the manager, instead of to each agent's
    own webhook, together with every business event. Off: back to direct
    dispatches. The agents' webhook settings are never touched, so turning
    it off is the rollback. Mirror state: a replay changes nothing.
    Not published as a business event (no event exists for it yet).
    UI-only (ADR-001, Exceptions).

    Raises CredentialsNeedAPerson or NoWorkspaceWebhook.
    """
    require_person(actor)
    with transaction.atomic():
        if not workspace_webhook_gateway.set_enabled(workspace_id, enabled):
            raise NoWorkspaceWebhook()

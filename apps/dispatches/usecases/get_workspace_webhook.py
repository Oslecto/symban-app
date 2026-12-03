from apps.agents.domain.webhooks import secret_prefix
from apps.dispatches.domain.health import WebhookHealth
from apps.dispatches.domain.workspace_webhooks import WorkspaceWebhookSettings
from apps.dispatches.gateways import workspace_webhook_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int) -> WorkspaceWebhookSettings | None:
    """The workspace webhook as the agents page shows it (K31.6), or None
    when the workspace has none. Read-only. Never the secret (only its
    prefix) nor the Authorization value (only whether one is saved).

    UI-only (ADR-001, Exceptions): agents do not read webhook settings.
    """
    row = workspace_webhook_gateway.find(workspace_id)
    if row is None:
        return None
    return WorkspaceWebhookSettings(
        manager_agent_id=row.manager_agent_id,
        manager_name=row.manager_agent.name,
        url=row.url,
        secret_prefix=secret_prefix(row.secret),
        has_authorization=bool(row.authorization),
        enabled=row.enabled,
        health=WebhookHealth(row.health),
        last_status_code=row.last_status_code,
        last_error=row.last_error,
        last_success_at=row.last_success_at,
        last_failure_at=row.last_failure_at,
    )

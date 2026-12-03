"""WorkspaceWebhook rows (K31.5): the opt-in manager webhook of a workspace
and the health of its endpoint. The agents page (K31.6) writes them; no
MCP tool does (ADR-001, Exceptions)."""

from django.utils import timezone

from apps.dispatches.domain.health import WebhookHealth
from apps.dispatches.models import WorkspaceWebhook


def save(
    workspace_id: int,
    manager_agent_id: int,
    url: str,
    secret: str,
    authorization: str = "",
    enabled: bool = False,
) -> WorkspaceWebhook:
    """Create or replace the workspace's webhook. The caller checks that
    the manager is an agent of the workspace (agent_gateway.is_in_workspace),
    validates the URL (https only, also a DB constraint) and issues the
    secret."""
    subscription, _ = WorkspaceWebhook.objects.update_or_create(
        workspace_id=workspace_id,
        defaults={
            "manager_agent_id": manager_agent_id,
            "url": url,
            "secret": secret,
            "authorization": authorization,
            "enabled": enabled,
        },
    )
    return subscription


def set_enabled(workspace_id: int, enabled: bool) -> bool:
    """Turn routing through the workspace webhook on or off. Agents' own
    webhook settings are not touched. False when the workspace has none."""
    updated = WorkspaceWebhook.objects.filter(workspace_id=workspace_id).update(
        enabled=enabled, updated_at=timezone.now()
    )
    return updated == 1


def find_enabled(workspace_id: int) -> WorkspaceWebhook | None:
    """The workspace's webhook when it is on, with the manager loaded."""
    return (
        WorkspaceWebhook.objects.select_related("manager_agent", "workspace")
        .filter(workspace_id=workspace_id, enabled=True)
        .first()
    )


def find(workspace_id: int) -> WorkspaceWebhook | None:
    """The workspace's webhook, on or off, with the manager loaded."""
    return (
        WorkspaceWebhook.objects.select_related("manager_agent", "workspace")
        .filter(workspace_id=workspace_id)
        .first()
    )


def lock(workspace_id: int) -> WorkspaceWebhook | None:
    """The workspace's webhook, row-locked until the transaction ends."""
    return WorkspaceWebhook.objects.select_for_update().filter(workspace_id=workspace_id).first()


def set_secret(workspace_id: int, secret: str) -> None:
    WorkspaceWebhook.objects.filter(workspace_id=workspace_id).update(
        secret=secret, updated_at=timezone.now()
    )


def reset_health(workspace_id: int) -> None:
    """Back to unknown, as before a first delivery: for a new URL, whose
    endpoint nothing has been sent to yet."""
    WorkspaceWebhook.objects.filter(workspace_id=workspace_id).update(
        health=WebhookHealth.UNKNOWN.value,
        last_status_code=None,
        last_error="",
        last_success_at=None,
        last_failure_at=None,
        updated_at=timezone.now(),
    )


def get(subscription_id: int) -> WorkspaceWebhook:
    return WorkspaceWebhook.objects.select_related("manager_agent", "workspace").get(
        pk=subscription_id
    )


def record_success(subscription_id: int, status_code: int) -> None:
    now = timezone.now()
    WorkspaceWebhook.objects.filter(pk=subscription_id).update(
        health=WebhookHealth.HEALTHY.value,
        last_status_code=status_code,
        last_error="",
        last_success_at=now,
        updated_at=now,
    )


def record_failure(subscription_id: int, status_code: int | None, error: str) -> None:
    """`error` must already be redacted (domain/redaction.py)."""
    now = timezone.now()
    WorkspaceWebhook.objects.filter(pk=subscription_id).update(
        health=WebhookHealth.FAILING.value,
        last_status_code=status_code,
        last_error=error[:200],
        last_failure_at=now,
        updated_at=now,
    )

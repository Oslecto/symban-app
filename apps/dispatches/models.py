import uuid

from django.db import models

from apps.agents.models import Agent
from apps.tasks.models import Task
from apps.workspaces.models import Workspace

# Mirrors DeliveryStatus (domain), pinned by test_models.py.
DELIVERY_STATUSES = ("pending", "sending", "delivered", "failed")
# Mirrors WebhookHealth (domain), pinned by test_models.py.
WEBHOOK_HEALTH_STATES = ("unknown", "healthy", "failing")


class WorkspaceWebhook(models.Model):
    """A workspace's opt-in manager webhook (K31.5): while `enabled`, an
    event that would wake agents through their own webhooks is delivered
    once, here, for `manager_agent` to route. Disabled (the default) or
    absent, deliveries go to each agent's webhook as before; the agents'
    webhook settings are never touched, so disabling is the rollback.

    `secret` and `authorization` are credentials, as on Agent: write-only,
    never in a payload, an error or a health message. The health fields
    describe the endpoint only; they never change an agent's status on a
    task. One per workspace for now.
    """

    workspace = models.OneToOneField(Workspace, on_delete=models.CASCADE, related_name="+")
    # Must belong to `workspace`: the caller of workspace_webhook_gateway.save
    # checks it (agent_gateway.is_in_workspace).
    manager_agent = models.ForeignKey(Agent, on_delete=models.CASCADE, related_name="+")
    url = models.CharField(max_length=500)
    secret = models.CharField(max_length=64)
    authorization = models.CharField(max_length=1000, blank=True, default="")
    enabled = models.BooleanField(default=False)
    health = models.CharField(
        max_length=10, choices=[(h, h) for h in WEBHOOK_HEALTH_STATES], default="unknown"
    )
    last_status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    # Redacted (domain/redaction.py) before it is stored.
    last_error = models.CharField(max_length=200, blank=True, default="")
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_failure_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            # It carries a credential (the Authorization header) and a
            # manager's view of the whole workspace: never in clear text.
            models.CheckConstraint(
                condition=models.Q(url__startswith="https://"),
                name="workspace_webhook_url_is_https",
            ),
            models.CheckConstraint(
                condition=~models.Q(secret=""), name="workspace_webhook_has_a_secret"
            ),
            models.CheckConstraint(
                condition=models.Q(health__in=WEBHOOK_HEALTH_STATES),
                name="workspace_webhook_health_is_known",
            ),
        ]

    def __str__(self) -> str:
        return f"Workspace webhook of {self.workspace_id} ({'on' if self.enabled else 'off'})"


class WebhookDelivery(models.Model):
    """One dispatch to an agent's webhook and how its delivery went (#26).

    `dispatch_id` is the idempotency key the agent sees: every attempt of one
    dispatch carries the same id and the same `payload` bytes. `status` moves
    by compare-and-set only (delivery_gateway), so two workers never send the
    same attempt.

    A workspace webhook delivery (K31.5) has `subscription` set: it goes to
    that URL, signed with its secret, and `agent` is the manager it is for.
    `event_id` then names the business event, unique per subscription, so
    the same event is never queued twice for one webhook. Both are empty on
    a direct delivery to an agent's own webhook.
    """

    dispatch_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    agent = models.ForeignKey(Agent, on_delete=models.CASCADE, related_name="+")
    # Null for a "Send test" dispatch. SET_NULL keeps the log when the task goes.
    task = models.ForeignKey(
        Task, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    subscription = models.ForeignKey(
        WorkspaceWebhook, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    event = models.CharField(max_length=40)
    event_id = models.CharField(max_length=64, blank=True, default="")
    payload = models.JSONField()
    status = models.CharField(
        max_length=10, choices=[(s, s) for s in DELIVERY_STATUSES], default="pending"
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    last_status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    last_error = models.CharField(max_length=200, blank=True, default="")
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["agent", "-created_at"], name="delivery_agent_recent")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=DELIVERY_STATUSES),
                name="webhook_delivery_status_is_known",
            ),
            models.UniqueConstraint(
                fields=["subscription", "event_id"],
                condition=models.Q(subscription__isnull=False),
                name="one_delivery_per_event_per_subscription",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.event} {self.dispatch_id} ({self.status})"

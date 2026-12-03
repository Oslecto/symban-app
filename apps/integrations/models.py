from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

from apps.agents.models import Agent
from apps.boards.models import Board, Column

# Mirror the domain enums (entities.py), pinned by test_models.py.
PRESETS = (
    "generic_json",
    "sentry",
    "github_issues",
    "typeform",
    "tally",
    "form",
    "email",
    "signups",
)
VERIFICATIONS = ("hmac", "token")
GROUPED_DONE = ("reopen", "new")
DELIVERY_STATUSES = ("received", "applied", "ignored", "failed", "rejected")
DELIVERY_EFFECTS = ("created", "commented", "reopened", "closed", "moved")


class Integration(models.Model):
    """An external tool that creates tasks on a board through an inbound
    webhook (ADR-002, K134). It is its own author on the timeline.

    The column is the destination: always a column of `board`, which the
    database checks with the composite foreign key
    `integration_column_is_on_its_board` (0001, raw SQL as in tasks 0011).
    PROTECT: removing a column moves its integrations first (remove_column).

    The secret is set only from the UI (ADR-001, "Integration secrets"):
    an HMAC key kept in clear to recompute signatures, or a bearer token kept
    only as its hash. Until then `verification` is empty, the integration
    "Needs secret" and accepts no delivery.
    """

    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name="integrations")
    column = models.ForeignKey(Column, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=40)
    preset = models.CharField(max_length=20, choices=[(p, p) for p in PRESETS])
    public_id = models.CharField(max_length=40, unique=True)
    enabled = models.BooleanField(default=True)
    verification = models.CharField(
        max_length=10, blank=True, default="", choices=[(v, v) for v in VERIFICATIONS]
    )
    secret = models.CharField(max_length=200, blank=True, default="")
    token_hash = models.CharField(max_length=128, blank=True, default="")
    secret_set_at = models.DateTimeField(null=True, blank=True)
    title_template = models.CharField(max_length=500)
    description_template = models.TextField(blank=True, default="")
    group_by_template = models.CharField(max_length=500, blank=True, default="")
    # The agent new tasks are assigned to, of `board` (the use case checks
    # it); SET_NULL so deleting an agent keeps the integration.
    assignee_agent = models.ForeignKey(
        Agent, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    on_grouped_done = models.CharField(
        max_length=10, default="reopen", choices=[(g, g) for g in GROUPED_DONE]
    )
    # K134.4: {action value: create|comment|close|reopen|ignore or
    # {"move_to": column id} (K326.4)}, a copy of
    # the preset's defaults the integration may edit (domain/rules.py). Empty
    # for presets whose deliveries carry no action.
    action_rules = models.JSONField(default=dict, blank=True)
    # K326.4: a generic JSON integration's event field, the payload path
    # whose value `action_rules` match; empty: every delivery creates. The
    # other presets read their action where their provider puts it.
    # db_default (K281): the previous release still inserts without it.
    action_path = models.CharField(max_length=100, blank=True, default="", db_default="")
    # Where `close` moves the group's task; null is the board's last column.
    # Kept on `board` by the use cases; SET_NULL: removing the column falls
    # back to the last one.
    close_column = models.ForeignKey(
        Column, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # K135: a public form's page and fields (domain/public_form.form_json),
    # only for preset `form`; empty for every other preset.
    form = models.JSONField(default=dict, blank=True)
    # K136: an email integration's address token, the part after the last
    # hyphen of `<slug>-<token>@in.symban.app` (domain/email.py). Its
    # credential: set and changed only from the UI. Empty until then
    # ("Needs address") and for every other preset.
    address_token = models.CharField(max_length=20, blank=True, default="")
    # K136: who may send it email and what replies do
    # (domain/email.email_json); empty for every other preset.
    email = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["board", Lower("name")]
        constraints = [
            models.UniqueConstraint(
                "board", Lower("name"), name="unique_integration_name_ci_per_board"
            ),
            models.CheckConstraint(
                condition=models.Q(public_id__startswith="ig_"),
                name="integration_public_id_has_prefix",
            ),
            models.CheckConstraint(
                condition=models.Q(preset__in=PRESETS), name="integration_preset_is_known"
            ),
            models.CheckConstraint(
                condition=models.Q(on_grouped_done__in=GROUPED_DONE),
                name="integration_grouped_done_is_known",
            ),
            # Exactly one credential, matching `verification`, or none at all.
            models.CheckConstraint(
                condition=models.Q(
                    verification="", secret="", token_hash="", secret_set_at__isnull=True
                )
                | models.Q(verification="hmac", token_hash="", secret_set_at__isnull=False)
                & ~models.Q(secret="")
                | models.Q(verification="token", secret="", secret_set_at__isnull=False)
                & ~models.Q(token_hash=""),
                name="integration_secret_matches_verification",
            ),
            # A public form (K135) always has its form, no secret (it is
            # sent from Symban's own page) and no assignee (what strangers
            # send never starts an agent); no other preset has a form.
            models.CheckConstraint(
                condition=models.Q(preset="form", verification="", assignee_agent__isnull=True)
                & ~models.Q(form={})
                | ~models.Q(preset="form") & models.Q(form={}),
                name="integration_form_matches_preset",
            ),
            # An email integration (K136) always has its settings, no
            # secret (its address is its credential) and no assignee (what
            # anyone may email never starts an agent); no other preset has
            # an address or email settings.
            models.CheckConstraint(
                condition=models.Q(preset="email", verification="", assignee_agent__isnull=True)
                & ~models.Q(email={})
                | ~models.Q(preset="email") & models.Q(email={}, address_token=""),
                name="integration_email_matches_preset",
            ),
            models.UniqueConstraint(
                "address_token",
                condition=~models.Q(address_token=""),
                name="unique_integration_address_token",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class IntegrationDelivery(models.Model):
    """One inbound delivery (K134.3): the deduplication record and the log
    a person reads (K134, decision 3). The body is never stored: only
    `extracted` (title, description, group), emptied once applied
    (ADR-002, item 4).

    `key` is the provider's delivery id or the body's hash; unique per
    integration, written before the effect (CLAUDE.md, "Idempotency"). A
    rejected delivery (refused at the door) has no key and no effect.
    `reason` is always our text, never the request's. Rows go after 7 days
    (the daily sweep), so the body-hash dedupe window is 7 days.
    """

    integration = models.ForeignKey(
        Integration, on_delete=models.CASCADE, related_name="deliveries"
    )
    key = models.CharField(max_length=100, blank=True, default="")
    status = models.CharField(max_length=10, choices=[(s, s) for s in DELIVERY_STATUSES])
    effect = models.CharField(
        max_length=10, blank=True, default="", choices=[(e, e) for e in DELIVERY_EFFECTS]
    )
    reason = models.CharField(max_length=200, blank=True, default="")
    extracted = models.JSONField(default=dict, blank=True)
    # A string: tasks.models imports this module (Activity names its
    # integration). SET_NULL: the log outlives a deleted task.
    task = models.ForeignKey(
        "tasks.Task", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    replays = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            # The rate limit counts, and the log lists, an integration's
            # newest deliveries.
            models.Index(fields=["integration", "-created_at"], name="integration_delivery_recent"),
        ]
        constraints = [
            models.UniqueConstraint(
                "integration",
                "key",
                condition=~models.Q(key=""),
                name="unique_integration_delivery_key",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=DELIVERY_STATUSES),
                name="integration_delivery_status_is_known",
            ),
            models.CheckConstraint(
                condition=models.Q(effect__in=("", *DELIVERY_EFFECTS)),
                name="integration_delivery_effect_is_known",
            ),
            # Rejected deliveries carry no key; accepted ones always do.
            models.CheckConstraint(
                condition=models.Q(status="rejected", key="")
                | ~models.Q(status="rejected") & ~models.Q(key=""),
                name="integration_delivery_key_unless_rejected",
            ),
        ]


class IntegrationGroup(models.Model):
    """ "Group by" (K134): the task a group's deliveries go to. One per key
    and integration; a delivery that starts a new task repoints it."""

    integration = models.ForeignKey(Integration, on_delete=models.CASCADE, related_name="groups")
    key = models.CharField(max_length=255)
    # CASCADE: with its task deleted, the group's next delivery starts anew.
    task = models.ForeignKey("tasks.Task", on_delete=models.CASCADE, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint("integration", "key", name="unique_integration_group_key"),
        ]

from django.conf import settings
from django.db import models

from apps.workspaces.models import Workspace

# Mirror EmailKind and EmailStatus (domain/emails.py), pinned by test_models.py.
KINDS = ("activation", "reactivation")
STATUSES = ("pending", "sent", "skipped", "failed")


class LifecycleEmail(models.Model):
    """One activation or reactivation email to one person (K322), written
    before it is sent. The unique (person, kind) is what makes it at most
    once per person, ever, whatever the sweeps and the replays. A failure
    stays here (`last_error`, `failed`) instead of the row going away."""

    person = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=20, choices=[(k, k) for k in KINDS])
    status = models.CharField(max_length=10, choices=[(s, s) for s in STATUSES], default="pending")
    attempts = models.PositiveSmallIntegerField(default=0)
    # When the last attempt was claimed; the sweep tries a pending one again
    # only after domain.timing.RETRY_AFTER.
    claimed_at = models.DateTimeField(null=True, blank=True)
    # A short error name (e.g. `timeout`), never the address.
    last_error = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["person", "kind"], name="unique_lifecycle_email"),
            models.CheckConstraint(
                condition=models.Q(kind__in=KINDS), name="lifecycle_email_kind_is_known"
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=STATUSES), name="lifecycle_email_status_is_known"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} to {self.person_id}: {self.status}"


class EmailOptOut(models.Model):
    """The person asked for no more activation or reactivation emails
    (K322). The row existing is the opt-out; transactional emails (password
    reset, invitations, sign-up) are not affected."""

    person = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"opt-out of {self.person_id}"


# Mirror OnboardingKind and OnboardingStatus (domain/onboarding.py), pinned
# by test_models.py.
ONBOARDING_KINDS = ("signup", "agent_connected", "first_card")
ONBOARDING_STATUSES = ("pending", "sending", "sent", "failed")
SIGNUP_METHODS = ("public", "invite")


class OnboardingEvent(models.Model):
    """One onboarding event of one person (K326.5): a row of the outbox the
    worker posts, signed, to the onboarding integration's public URL. The
    unique (person, kind) makes it once per person, ever; it is written in
    the transaction of the change it announces. No email nor body is kept:
    the payload is read when it is sent. A failure stays (`last_error`,
    `failed`) and is not sent again; the person's later events carry the
    same block about them."""

    person = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=20, choices=[(k, k) for k in ONBOARDING_KINDS])
    # The door the person came in by (signup_completed's), sent with every
    # event so whichever arrives first can make the card.
    method = models.CharField(max_length=10, choices=[(m, m) for m in SIGNUP_METHODS])
    status = models.CharField(
        max_length=10, choices=[(s, s) for s in ONBOARDING_STATUSES], default="pending"
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    # When the last attempt was claimed: a row `sending` for long lost its
    # worker (domain.onboarding.STUCK_AFTER).
    claimed_at = models.DateTimeField(null=True, blank=True)
    # A short error name (`timeout`, `http_503`), never a body.
    last_error = models.CharField(max_length=64, blank=True, default="")
    occurred_at = models.DateTimeField()
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["person", "kind"], name="unique_onboarding_event"),
            models.CheckConstraint(
                condition=models.Q(kind__in=ONBOARDING_KINDS), name="onboarding_event_kind_is_known"
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=ONBOARDING_STATUSES),
                name="onboarding_event_status_is_known",
            ),
            models.CheckConstraint(
                condition=models.Q(method__in=SIGNUP_METHODS),
                name="onboarding_event_method_is_known",
            ),
        ]
        indexes = [models.Index(fields=["status"], name="onboarding_event_status")]

    def __str__(self) -> str:
        return f"{self.kind} of {self.person_id}: {self.status}"

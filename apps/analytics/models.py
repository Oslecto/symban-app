from django.db import models


class OutboxEvent(models.Model):
    """One analytics event waiting for, or done with, its trip to Amplitude
    (K206). The row is written in the producer's transaction and the job
    carries its id only. No foreign key: the payload holds ids already, and
    deleting a person or a workspace must not wait on analytics."""

    # Amplitude's dedup key, born with the row: every resend of this row is
    # the same event to Amplitude.
    insert_id = models.UUIDField(unique=True)
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"{self.payload.get('event_type', '?')} {self.insert_id}"


class Milestone(models.Model):
    """A first that happened (K209, domain/milestones.py): `subject_id` is
    an agent or a workspace, as `kind` says. The unique constraint is what
    makes the event behind it go out once, even under two concurrent calls.
    No foreign key, as for OutboxEvent: deleting an agent must not wait on
    analytics, and its milestone must not come back if the id is reused
    (Postgres never reuses one)."""

    kind = models.CharField(max_length=40)
    subject_id = models.BigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            # Also the index the per-call reached() check reads.
            models.UniqueConstraint(fields=["kind", "subject_id"], name="unique_milestone")
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.subject_id}"

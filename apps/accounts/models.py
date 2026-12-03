from django.conf import settings
from django.db import models


class PasswordResetEmail(models.Model):
    """One password reset someone asked for (K117).

    The request page writes one row for every well-formed email, whether
    or not it has an account, and queues its id: the same work in every
    case, so the response time does not tell whether the account exists
    (#203 review). The worker decides: it finds the account (`user`, NULL
    until then and for an email with none), applies the rate limit, claims
    the row with a compare-and-set on `sent_at` (NULL -> now, back to NULL
    if sending fails), makes the token and sends. The token is never stored
    here or in the queue. Rows older than a day are purged daily.
    """

    # As typed, normalised (domain.reset.normalize_email).
    email = models.CharField(max_length=254)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+", null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["user", "-created_at"], name="accounts_reset_user_recent"),
            models.Index(fields=["created_at"], name="accounts_reset_created"),
        ]

    def __str__(self) -> str:
        return f"Password reset email {self.pk} ({self.email})"


class PendingEmailChange(models.Model):
    """One sign-in email change waiting for the new address to confirm it
    (K156.3). The link's token is never stored, only its hash. Opening the
    link, cancelling, or asking again replaces or deletes the row, so the
    previous link stops working. The login email stays on the user until
    the link is opened.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="pending_email_change"
    )
    new_email = models.CharField(max_length=254)
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    def __str__(self) -> str:
        return f"Pending email change {self.pk} for user {self.user_id}"

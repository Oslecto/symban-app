"""Someone asked for a password reset link (K117)."""

from django.db import transaction

from apps.accounts.domain.reset import normalize_email
from apps.accounts.gateways import password_reset_gateway, queue_gateway
from core.user_action import user_action


# UI-only (ADR-001, "Password reset"): a person without a session asks;
# an agent has no password, and a tool would let it email people.
@user_action(ui_only=True)
def execute(email: str) -> None:
    """Record the request and queue it; the worker decides whether an email
    goes out (send_password_reset_email).

    The same work for every well-formed email (one row, one job), whether
    it has an account, an inactive one, or one inside the five-minute
    window: the response time must not tell them apart (#203 review;
    approval #45, decision 3). Raises BlankResetEmail.
    """
    normalized = normalize_email(email)
    with transaction.atomic():
        reset_email_id = password_reset_gateway.create(normalized)
        queue_gateway.enqueue_reset_email(reset_email_id)

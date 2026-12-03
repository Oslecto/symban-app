"""Drop the pending sign-in email change so its link stops working (K156.3)."""

from django.db import transaction

from apps.accounts.gateways import email_change_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(user_id: int) -> str | None:
    """The address that was waiting, or None when nothing was. Doing it
    twice deletes nothing the second time.

    UI-only (ADR-001, "Account email").
    """
    with transaction.atomic():
        email_change_gateway.lock_user(user_id)
        return email_change_gateway.delete_pending(user_id)

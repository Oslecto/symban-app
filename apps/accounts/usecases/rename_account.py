from typing import TYPE_CHECKING

from django.db import transaction

from apps.accounts.domain.names import normalize_person_name
from apps.accounts.gateways import account_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from django.contrib.auth.models import User


# UI-only (ADR-001, "Account name"): the page renames request.user only.
# An agent must not change a person's name.
@user_action(ui_only=True)
def execute(user_id: int, name: str) -> "User":
    """There is no timeline for an account change (same as password reset)."""
    normalized = normalize_person_name(name)
    with transaction.atomic():
        return account_gateway.rename(user_id, normalized)

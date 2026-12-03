from django.db import transaction

from apps.accounts.domain.notifications import NotificationPreferences
from apps.workspaces.gateways import membership_gateway
from core.user_action import user_action


# UI-only (ADR-001, "A person's browser notifications"): the page changes
# request.user's choice only. An agent must not change a person's
# notifications.
@user_action(ui_only=True)
def execute(
    workspace_id: int, user_id: int, preferences: NotificationPreferences
) -> NotificationPreferences:
    """Save the person's choice in the workspace (K232) and return it. No
    timeline, as for the name and the photo: it changes no task."""
    with transaction.atomic():
        membership_gateway.set_notification_preferences(
            workspace_id, user_id, browser=preferences.browser, sound=preferences.sound
        )
    return preferences

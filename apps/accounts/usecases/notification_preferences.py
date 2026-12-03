from apps.accounts.domain.notifications import DEFAULT_PREFERENCES, NotificationPreferences
from apps.workspaces.gateways import membership_gateway
from core.user_action import user_action


# UI-only (ADR-001, "A person's browser notifications"): the Account page
# reads the signed-in person's own choice.
@user_action(ui_only=True)
def execute(user_id: int) -> NotificationPreferences:
    """The person's notification choice (K232); the defaults without a
    workspace yet."""
    saved = membership_gateway.notification_preferences(user_id)
    if saved is None:
        return DEFAULT_PREFERENCES
    browser, sound = saved
    return NotificationPreferences(browser=browser, sound=sound)

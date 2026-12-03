from dataclasses import dataclass


@dataclass(frozen=True)
class NotificationPreferences:
    """What the person wants from Symban on the open board (K232, K241): browser
    notifications for mentions and approval requests in a background tab,
    and a short sound, which stands on its own (K238.2). Per person, so it follows them to every device; whether a browser
    allows notifications is that browser's own permission, never stored."""

    browser: bool
    sound: bool


# Notifications need the browser's permission, which is only asked on a
# click, so they start off. The sound needs no permission and starts on.
DEFAULT_PREFERENCES = NotificationPreferences(browser=False, sound=True)

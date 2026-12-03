class LifecycleError(Exception):
    """Base of the lifecycle app's domain errors."""


class EventsUnanswered(LifecycleError):
    """The onboarding event's POST got no status (K326.5): it timed out or
    never got through. Worth another try."""

    def __init__(self, timed_out: bool) -> None:
        super().__init__("timeout" if timed_out else "network")
        self.timed_out = timed_out


class LifecycleEmailNotFound(LifecycleError):
    """The email row a job names is gone (its person or workspace was deleted)."""


class PlaceholderInEmail(LifecycleError):
    """The rendered email still has a `[GROWTH:` placeholder: its texts were
    not replaced by Growth's approved ones, so it must not go out."""


class InvalidUnsubscribeToken(Exception):
    """An unsubscribe link we did not sign, or whose person is gone."""

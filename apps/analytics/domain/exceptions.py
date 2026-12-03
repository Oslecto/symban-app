class UnknownAnalyticsEvent(Exception):
    """An event, or one of its properties, is not in the EVENTS registry.
    The registry is the barrier against personal data (an email, a name, a
    card's text) slipping into what goes to Amplitude."""


class InvalidAnalyticsEvent(Exception):
    """An event Amplitude cannot take: no person nor device to count it
    under, or a naive time."""


class AnalyticsRejected(Exception):
    """Amplitude refused the event (400, 413): sending it again would be
    refused again. Never names the API key nor the body."""

    def __init__(self, status: int) -> None:
        super().__init__(f"Amplitude refused the event (HTTP {status}).")
        self.status = status


class AnalyticsUnavailable(Exception):
    """Amplitude did not take the event this time (unreachable, timeout,
    429, 5xx): worth sending again later. Never names the API key nor the
    body."""

    def __init__(self, status: int | None) -> None:
        detail = f"HTTP {status}" if status is not None else "no response"
        super().__init__(f"Amplitude is unavailable ({detail}).")
        self.status = status


class OutboxEventNotFound(Exception):
    """The outbox row a job names is gone (purged)."""


class AnalyticsOff(Exception):
    """AMPLITUDE_API_KEY is not set: nothing is recorded nor sent."""

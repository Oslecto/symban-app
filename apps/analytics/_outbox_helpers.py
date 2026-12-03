"""Builds outbox rows the way producers do: through outbox_gateway.record,
with analytics on (the test asks for `amplitude_on` or `fake_amplitude`)."""

from datetime import UTC, datetime, timedelta
from typing import Any

from apps.analytics.domain.events import CHECK_EVENT, AnalyticsEvent
from apps.analytics.gateways import outbox_gateway
from apps.analytics.models import OutboxEvent


def a_pending_row() -> OutboxEvent:
    outbox_gateway.record(
        AnalyticsEvent(CHECK_EVENT, time=datetime(2026, 11, 19, 20, tzinfo=UTC), user_id=7)
    )
    return OutboxEvent.objects.latest("pk")


def age(row_id: int, by: timedelta) -> None:
    """Move a row into the past, instead of mocking the clock."""
    row = OutboxEvent.objects.get(pk=row_id)
    OutboxEvent.objects.filter(pk=row_id).update(created_at=row.created_at - by)


def recorded(event_type: str) -> list[dict[str, Any]]:
    """The stored Amplitude payloads of one event type, oldest first: what
    another app's tests read to see an event its use case recorded. Any:
    Amplitude's JSON shape."""
    return [
        row.payload
        for row in OutboxEvent.objects.order_by("pk")
        if row.payload["event_type"] == event_type
    ]


def analytics_on(settings: Any) -> None:
    """Analytics on, for another app's tests (this app's have the
    `amplitude_on` fixture). Any: pytest-django's settings wrapper."""
    settings.AMPLITUDE_API_KEY = "amp_test_key_k208"  # pragma: allowlist secret

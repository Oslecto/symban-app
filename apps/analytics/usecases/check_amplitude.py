"""`manage.py amplitude_check` (K206.2): one test event straight to
Amplitude, not through the outbox, to prove the key and the region work."""

from uuid import uuid4

from django.utils.timezone import now

from apps.analytics.domain.events import CHECK_EVENT, AnalyticsEvent, amplitude_event
from apps.analytics.domain.exceptions import AnalyticsOff
from apps.analytics.gateways import amplitude_gateway

# A device, not a person: the check must not count as anyone's activity.
DEVICE_ID = "symban-check"


def execute() -> None:
    """Raises AnalyticsOff without the key; AnalyticsRejected or
    AnalyticsUnavailable as amplitude_gateway.send does. A new insert_id per
    run: each check shows up in Amplitude."""
    if not amplitude_gateway.is_configured():
        raise AnalyticsOff()
    event = AnalyticsEvent(CHECK_EVENT, time=now(), device_id=DEVICE_ID)
    amplitude_gateway.send(amplitude_event(event, str(uuid4())))

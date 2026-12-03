"""K207: an anonymous visitor loaded a public page (`landing_viewed`).

Called by core.page_views.tracks_page_view after the page rendered. Each
load is one event: a reload counts twice, as the card asks. Replaying the
send job is safe: send_event marks the row once and Amplitude drops a
repeated insert_id.
"""

from uuid import uuid4

from django.db import transaction
from django.utils.timezone import now

from apps.analytics.domain.events import LANDING_VIEWED, AnalyticsEvent
from apps.analytics.domain.page_views import (
    PageVisit,
    device_id_from,
    is_trackable,
    page_view_properties,
)
from apps.analytics.gateways import amplitude_gateway, outbox_gateway
from core.user_action import user_action


# UI-only (ADR-001, "Visitor analytics"): telemetry of an anonymous
# visitor, not a capability of a person or an agent.
@user_action(ui_only=True)
def execute(visit: PageVisit, device_id: str | None) -> str | None:
    """Record the view and return the device id the visitor's cookie keeps
    (theirs, or a new one when it is missing or not ours). None when the
    view does not count, or analytics is off: then no cookie is set."""
    if not amplitude_gateway.is_configured() or not is_trackable(visit):
        return None
    # A cookie in another spelling of a UUID comes back canonical, so the
    # decorator reissues it in the form signup_completed sends (K208).
    device_id = device_id_from(device_id) or str(uuid4())
    event = AnalyticsEvent(
        LANDING_VIEWED, time=now(), device_id=device_id, properties=page_view_properties(visit)
    )
    with transaction.atomic():
        outbox_gateway.record(event)
    return device_id

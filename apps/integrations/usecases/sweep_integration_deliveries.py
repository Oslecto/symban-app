"""The daily sweep of the delivery log (K134.3), run by a django-q Schedule."""

from django.utils.timezone import now

from apps.integrations.domain.deliveries import KEEP_DELIVERIES_FOR, KEEP_REJECTED
from apps.integrations.gateways import delivery_gateway


def execute() -> int:
    """Delete deliveries older than KEEP_DELIVERIES_FOR, then each
    integration's rejected ones beyond its KEEP_REJECTED newest; return how
    many. Idempotent: a second run in a row finds nothing to delete."""
    old = delivery_gateway.delete_created_before(now() - KEEP_DELIVERIES_FOR)
    return old + delivery_gateway.delete_rejected_beyond(KEEP_REJECTED)

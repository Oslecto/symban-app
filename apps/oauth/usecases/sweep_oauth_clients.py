from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.oauth.gateways import oauth_client_gateway, oauth_token_gateway

# D16: a client that registered itself and got no approval within a week was
# abandoned, or was one of a flood of anonymous registrations.
UNCONNECTED_CLIENT_DAYS = 7


def execute() -> int:
    """The daily OAuth sweep (a django-q Schedule, K107 D16): delete the
    self-registered clients nobody connected within a week, then the expired
    tokens and grants (the toolkit's `cleartokens`). An idempotent sweep: it
    recomputes its targets every run, so a repeat deletes only what has
    become stale since. Returns how many clients it deleted.

    Not a user action: only the worker runs it.
    """
    cutoff = timezone.now() - timedelta(days=UNCONNECTED_CLIENT_DAYS)
    with transaction.atomic():
        deleted = oauth_client_gateway.delete_unconnected_registered_before(cutoff)
    oauth_token_gateway.clear_expired_tokens()
    return deleted

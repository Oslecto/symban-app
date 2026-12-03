"""The daily purge of sign-up rows (K166.1), run by a django-q Schedule."""

from django.utils.timezone import now

from apps.workspaces.gateways import signup_gateway


def execute() -> int:
    """Delete the rows whose link has expired and return how many. A used
    link expires like any other. Idempotent: a second run in a row finds
    nothing to delete."""
    return signup_gateway.delete_expired(now())

"""The daily purge of password reset rows (K117), run by a django-q Schedule."""

from django.utils.timezone import now

from apps.accounts.domain.reset import KEEP_FOR
from apps.accounts.gateways import password_reset_gateway


def execute() -> int:
    """Delete the rows older than KEEP_FOR and return how many. Idempotent:
    a second run in a row finds nothing to delete."""
    return password_reset_gateway.delete_created_before(now() - KEEP_FOR)

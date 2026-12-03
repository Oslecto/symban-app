"""Activation and reactivation emails (K322): reading their cutoff.

Not a settings module itself (no star-import of base): base.py calls it.
"""

from datetime import UTC, datetime

from django.core.exceptions import ImproperlyConfigured


def lifecycle_emails_start(raw: str, *, enabled: bool) -> datetime | None:
    """LIFECYCLE_EMAILS_START as an aware datetime: only people who signed
    up from then on get these emails. An ISO date or datetime; one with no
    offset is UTC. Refuses to boot with the emails on and no start: every
    old account would get one in the first hour."""
    if not raw:
        if enabled:
            raise ImproperlyConfigured(
                "LIFECYCLE_EMAILS_ENABLED needs LIFECYCLE_EMAILS_START (an ISO date, "
                "e.g. 2026-12-01): accounts made before it never get these emails."
            )
        return None
    try:
        start = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ImproperlyConfigured(
            f"LIFECYCLE_EMAILS_START must be an ISO date or datetime — got {raw!r}"
        ) from exc
    return start if start.tzinfo is not None else start.replace(tzinfo=UTC)

"""Which lifecycle email an owner is due (K322). Pure: the caller has
already left out who never gets one (opted out, staff, signed up before
the start, internal workspaces); this decides on time and use only."""

from datetime import datetime, timedelta

from apps.lifecycle.domain.emails import EmailKind, Owner
from apps.lifecycle.domain.timing import ACTIVATION_DELAY, REACTIVATION_IDLE


def due_email(
    owner: Owner,
    now: datetime,
    *,
    activation_delay: timedelta = ACTIVATION_DELAY,
    reactivation_idle: timedelta = REACTIVATION_IDLE,
) -> EmailKind | None:
    """ACTIVATION once `activation_delay` passed since sign-up with no agent
    connected and no card written; REACTIVATION once `reactivation_idle`
    passed since the last write on a card. The two never overlap: one
    needs no write, the other a write."""
    if owner.last_write_at is not None:
        idle = now - owner.last_write_at >= reactivation_idle
        return EmailKind.REACTIVATION if idle else None
    if owner.has_agent or now - owner.joined_at < activation_delay:
        return None
    return EmailKind.ACTIVATION

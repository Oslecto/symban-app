"""Whether an integration takes deliveries now, one decision for the
HTTP hook, the public form, email and the workers (K157.3)."""

from typing import TYPE_CHECKING

from apps.integrations.domain.deliveries import BOARD_ARCHIVED, TURNED_OFF

if TYPE_CHECKING:
    from apps.integrations.models import Integration


def off_reason(integration: "Integration") -> str | None:
    """Why the integration takes nothing, None when it is on. It is off
    when switched off, or while its board is archived: `enabled` is left
    as its owner set it, so restoring the board brings it back as it was."""
    if not integration.enabled:
        return TURNED_OFF
    if integration.board.archived_at is not None:
        return BOARD_ARCHIVED
    return None


def switched_on(integration: "Integration") -> bool:
    return off_reason(integration) is None

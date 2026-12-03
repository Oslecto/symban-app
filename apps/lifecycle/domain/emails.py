"""The activation and reactivation emails (K322): which ones exist, the
states one goes through and what the rule reads. Pure: no Django."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class EmailKind(StrEnum):
    # To the owner of a workspace with no agent connected and no card written.
    ACTIVATION = "activation"
    # To the owner of a workspace whose cards stopped being written.
    REACTIVATION = "reactivation"


class EmailStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    # No longer due when its job ran (the person connected an agent, opted out).
    SKIPPED = "skipped"
    # Resend refused it, or its last attempt failed.
    FAILED = "failed"


@dataclass(frozen=True)
class Owner:
    """What the rule needs to know about the owner of a workspace.
    `last_write_at` is the newest timeline entry on the workspace's cards
    made by a person or an agent (an integration's or the system's do not
    count); None when there is none."""

    person_id: int
    workspace_id: int
    joined_at: datetime
    has_agent: bool
    last_write_at: datetime | None


@dataclass(frozen=True)
class DueEmail:
    person_id: int
    workspace_id: int
    kind: EmailKind


# Growth writes the texts; until the owner approves them the templates carry
# this marker, and an email that still has it is never sent (K322).
GROWTH_MARKER = "[GROWTH:"


def has_placeholder(*parts: str) -> bool:
    """Whether any rendered part (subject, text, HTML) still has a
    placeholder in place of Growth's text."""
    return any(GROWTH_MARKER in part for part in parts)


def idempotency_key(kind: EmailKind, person_id: int) -> str:
    """Resend's key for this email: fixed per person and kind, so every
    attempt and every replay is the same email to Resend."""
    return f"lifecycle-{kind}-{person_id}"

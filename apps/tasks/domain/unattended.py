"""A board nobody attends (K179, K180): the agents stopped answering, or
never started; and the cards that wait for an agent's reply. One rule,
read by the MCP `get_board_summary` and by the board page, so the page
never shows what an agent cannot read (ADR-001). Since K346 the two are
apart: whether the board's agents run depends only on their last entry
on the board, never on a card that waits (that card says so itself)."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from apps.tasks.domain.activity import ActivityKind

# A routine runs at most hourly, so an entry at 10:01 is answered at 11:00:
# 1 h would light up on every normal cycle, 2 h lights up on the second
# missed run (K180, approval 158).
UNATTENDED_AFTER = timedelta(hours=2)
# No agent wrote on any card of the board for this long (the owner, approval
# 161: 6 h, not the proposed 24 h).
IDLE_AFTER = timedelta(hours=6)


@dataclass(frozen=True)
class CardWatch:
    """What the rule reads of one card on the board (not archived).
    `newest_actor` is the newest timeline entry's actor kind (`person`,
    `agent`, `integration`, `system`), None without entries."""

    task_id: int
    has_agent: bool
    in_last_column: bool
    has_open_approval: bool
    stalled: bool
    last_activity_at: datetime | None
    newest_actor: str | None
    newest_kind: ActivityKind | None


@dataclass(frozen=True)
class Wait:
    """A card waiting for an agent, by id and key, since when."""

    task_id: int
    key: str
    since: datetime


@dataclass(frozen=True)
class Unattended:
    """No agent wrote on the board for over IDLE_AFTER, or ever, since
    `since`: their last entry, or the board's creation."""

    since: datetime


# Entries by a person or an integration that ask an agent to act; an edit,
# an attachment or a tag does not (K180, decision 3).
_ASKING_ACTORS = frozenset({"person", "integration"})
_ASKING_KINDS = frozenset(
    {
        ActivityKind.COMMENT,
        ActivityKind.APPROVED,
        ActivityKind.REPLIED,
        ActivityKind.CREATED,
        ActivityKind.MOVED,
        ActivityKind.ASSIGNED,
    }
)


def waiting_since(card: CardWatch) -> datetime | None:
    """Since when the card waits for an agent, None when it does not. It
    waits when an agent is on it, it is not done (last column) nor waiting
    on a person (open approval), and either its working agent went quiet
    (stalled) or a person or an integration spoke last. Either way the
    wait starts at the card's newest entry."""
    if not card.has_agent or card.in_last_column or card.has_open_approval:
        return None
    asked = card.newest_actor in _ASKING_ACTORS and card.newest_kind in _ASKING_KINDS
    return card.last_activity_at if card.stalled or asked else None


def unanswered_for(card: CardWatch, now: datetime) -> timedelta | None:
    """How long the card has waited for an agent's reply, once that is over
    UNATTENDED_AFTER (K346: its "No agent reply for ..." badge); None
    before, when it does not wait, or when it is stalled, which says so
    with a badge of its own (K70)."""
    since = None if card.stalled else waiting_since(card)
    if since is None or now - since <= UNATTENDED_AFTER:
        return None
    return now - since


def late(now: datetime, waits: Iterable[Wait]) -> tuple[Wait, ...]:
    """The cards that waited for an agent over UNATTENDED_AFTER, oldest
    first."""
    return tuple(
        sorted(
            (wait for wait in waits if now - wait.since > UNATTENDED_AFTER),
            key=lambda wait: (wait.since, wait.task_id),
        )
    )


def unattended(
    now: datetime, last_agent_activity_at: datetime | None, board_created_at: datetime
) -> Unattended | None:
    """The board is unattended when no agent wrote on it for over
    IDLE_AFTER, or ever (a new board is, at once, since its creation);
    else None. A card that waits does not count (K346)."""
    if last_agent_activity_at is None:
        return Unattended(board_created_at)
    if now - last_agent_activity_at > IDLE_AFTER:
        return Unattended(last_agent_activity_at)
    return None


def next_change(
    now: datetime, waits: Iterable[Wait], last_agent_activity_at: datetime | None
) -> datetime | None:
    """When time alone next changes what `unattended` or `late` says, None
    when it never will: no write marks that moment, so the open board asks
    again then (K180), as it does for the next stalled card (K70). A card
    that starts to wait later (it stalls) moves the version by itself."""
    crossings = [wait.since + UNATTENDED_AFTER for wait in waits]
    if last_agent_activity_at is not None:
        crossings.append(last_agent_activity_at + IDLE_AFTER)
    return min((at for at in crossings if at > now), default=None)

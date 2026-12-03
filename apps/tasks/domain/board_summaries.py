"""A board in a few lines (K179): how many cards each column holds and the
cards that need someone's attention, so a routine need not read the board."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from apps.tasks.domain.statuses import AgentStatus, StatusVia
from apps.tasks.domain.unattended import Unattended, Wait

# Keeps the summary under its token budget on any board (K179, decision 4).
ATTENTION_LIMIT = 25


@dataclass(frozen=True)
class ColumnCount:
    id: int
    name: str
    count: int


@dataclass(frozen=True)
class AttentionAgent:
    id: int
    name: str
    status: AgentStatus
    # K240: whose connection the status came through.
    via: StatusVia | None = None


@dataclass(frozen=True)
class AttentionCard:
    """`waiting`: the card has an open approval request (waiting on you)."""

    id: int
    key: str
    title: str
    column_id: int
    agents: tuple[AttentionAgent, ...]
    stalled: bool
    waiting: bool


@dataclass(frozen=True)
class BlockedCard:
    """A card with a dependency not done yet, and the keys it waits on."""

    id: int
    key: str
    column_id: int
    blocked_by: tuple[str, ...]


@dataclass(frozen=True)
class BoardSummary:
    board_id: int
    board_name: str
    version: str
    cursor: int
    columns: tuple[ColumnCount, ...]
    attention: tuple[AttentionCard, ...]
    attention_more: int
    last_agent_activity_at: datetime | None
    unattended: Unattended | None
    # K180: when time alone next changes `unattended` (None: never). The
    # board page asks again then; the MCP tool leaves it out.
    changes_at: datetime | None
    blocked: tuple[BlockedCard, ...] = ()
    blocked_more: int = 0
    # K346: the cards that waited for an agent over 2 h, oldest first, apart
    # from `unattended` (the board's agents); at most ATTENTION_LIMIT.
    waiting_for_agent: tuple[Wait, ...] = ()
    waiting_for_agent_more: int = 0


def _rank(card: AttentionCard) -> int | None:
    """Most urgent first: a stuck agent, an agent in error, a question
    waiting on a person, then plain work in progress (K179, Design). None: no attention."""
    statuses = {agent.status for agent in card.agents}
    if card.stalled:
        return 0
    if AgentStatus.ERROR in statuses:
        return 1
    if card.waiting:
        return 2
    if AgentStatus.WORKING in statuses:
        return 3
    return None


def attention(cards: Iterable[AttentionCard]) -> tuple[tuple[AttentionCard, ...], int]:
    """The cards that need attention, most urgent first and in the given
    (board) order within each rank, at most ATTENTION_LIMIT; and how many
    more were left out."""
    ranked = [(rank, card) for card in cards if (rank := _rank(card)) is not None]
    ordered = [card for _, card in sorted(ranked, key=lambda pair: pair[0])]
    return tuple(ordered[:ATTENTION_LIMIT]), max(len(ordered) - ATTENTION_LIMIT, 0)


def capped[T](items: Iterable[T]) -> tuple[tuple[T, ...], int]:
    """At most ATTENTION_LIMIT of the items, in their order, under the same
    token budget (the blocked cards, K212.3; those waiting for an agent,
    K346); and how many more were left out."""
    listed = tuple(items)
    return listed[:ATTENTION_LIMIT], max(len(listed) - ATTENTION_LIMIT, 0)

import pytest

from apps.tasks.domain.board_summaries import (
    ATTENTION_LIMIT,
    AttentionAgent,
    AttentionCard,
    BlockedCard,
    attention,
    capped,
)
from apps.tasks.domain.statuses import AgentStatus


def _card(task_id: int, *statuses: AgentStatus, stalled: bool = False, waiting: bool = False):
    return AttentionCard(
        id=task_id,
        key=f"K{task_id}",
        title="Card",
        column_id=1,
        agents=tuple(AttentionAgent(i, f"A{i}", status) for i, status in enumerate(statuses)),
        stalled=stalled,
        waiting=waiting,
    )


@pytest.mark.unit
class TestAttention:
    def test_keeps_working_error_stalled_and_waiting_cards_only(self) -> None:
        quiet = _card(1, AgentStatus.STOPPED, AgentStatus.NONE)
        working = _card(2, AgentStatus.WORKING)
        error = _card(3, AgentStatus.ERROR)
        waiting = _card(4, waiting=True)

        assert attention([quiet, working, error, waiting]) == ((error, waiting, working), 0)

    def test_orders_stalled_error_waiting_working_keeping_board_order(self) -> None:
        working_a = _card(1, AgentStatus.WORKING)
        waiting = _card(2, AgentStatus.STOPPED, waiting=True)
        stalled = _card(3, AgentStatus.WORKING, stalled=True)
        error = _card(4, AgentStatus.ERROR)
        working_b = _card(5, AgentStatus.WORKING)

        shown, _ = attention([working_a, waiting, stalled, error, working_b])

        assert [card.id for card in shown] == [3, 4, 2, 1, 5]

    def test_shows_at_most_the_limit_and_counts_the_rest(self) -> None:
        cards = [_card(i, AgentStatus.WORKING) for i in range(ATTENTION_LIMIT + 3)]

        shown, more = attention(cards)

        assert (ATTENTION_LIMIT, len(shown), more) == (25, 25, 3)
        assert shown == tuple(cards[:25])


@pytest.mark.unit
class TestCapped:
    def test_shows_at_most_the_limit_in_board_order_and_counts_the_rest(self) -> None:
        cards = [BlockedCard(i, f"K{i}", 1, ("K1",)) for i in range(ATTENTION_LIMIT + 2)]

        shown, more = capped(cards)

        assert (shown, more) == (tuple(cards[:25]), 2)

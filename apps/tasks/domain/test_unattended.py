from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.unattended import (
    IDLE_AFTER,
    UNATTENDED_AFTER,
    CardWatch,
    Unattended,
    Wait,
    late,
    next_change,
    unanswered_for,
    unattended,
    waiting_since,
)

NOW = datetime(2026, 11, 12, 20, 0, tzinfo=UTC)
CREATED = NOW - timedelta(days=10)
# A card a person commented on 3 h ago, with an agent on it: waiting.
ASKED = CardWatch(
    task_id=7,
    has_agent=True,
    in_last_column=False,
    has_open_approval=False,
    stalled=False,
    last_activity_at=NOW - timedelta(hours=3),
    newest_actor="person",
    newest_kind=ActivityKind.COMMENT,
)


@pytest.mark.unit
class TestWaitingSince:
    @pytest.mark.parametrize(
        "kind",
        [
            ActivityKind.COMMENT,
            ActivityKind.APPROVED,
            ActivityKind.REPLIED,
            ActivityKind.CREATED,
            ActivityKind.MOVED,
            ActivityKind.ASSIGNED,
        ],
    )
    def test_a_person_spoke_last_with_an_action_kind(self, kind: ActivityKind) -> None:
        assert waiting_since(replace(ASKED, newest_kind=kind)) == NOW - timedelta(hours=3)

    def test_an_integration_spoke_last(self) -> None:
        assert waiting_since(replace(ASKED, newest_actor="integration")) == ASKED.last_activity_at

    @pytest.mark.parametrize(
        "kind",
        [
            ActivityKind.EDITED,
            ActivityKind.ATTACHED,
            ActivityKind.UNASSIGNED,
            ActivityKind.STATUS_CHANGED,
            ActivityKind.ARCHIVED,
        ],
    )
    def test_an_entry_that_asks_nothing_does_not_wait(self, kind: ActivityKind) -> None:
        assert waiting_since(replace(ASKED, newest_kind=kind)) is None

    @pytest.mark.parametrize("actor", ["agent", "system"])
    def test_the_agent_or_the_system_spoke_last(self, actor: str) -> None:
        assert waiting_since(replace(ASKED, newest_actor=actor)) is None

    def test_a_stalled_card_waits_since_its_last_activity(self) -> None:
        card = replace(ASKED, stalled=True, newest_actor="agent", newest_kind=None)

        assert waiting_since(card) == NOW - timedelta(hours=3)

    def test_without_an_agent_nothing_waits(self) -> None:
        assert waiting_since(replace(ASKED, has_agent=False)) is None

    def test_in_the_last_column_nothing_waits(self) -> None:
        assert waiting_since(replace(ASKED, in_last_column=True)) is None

    def test_an_open_approval_is_the_persons_turn(self) -> None:
        assert waiting_since(replace(ASKED, has_open_approval=True, stalled=True)) is None

    def test_a_card_with_no_entry_does_not_wait(self) -> None:
        card = replace(ASKED, last_activity_at=None, newest_actor=None, newest_kind=None)

        assert waiting_since(card) is None


@pytest.mark.unit
class TestUnattended:
    """K346: only the board's last agent entry decides it."""

    def test_the_limits(self) -> None:
        assert (timedelta(hours=2), timedelta(hours=6)) == (UNATTENDED_AFTER, IDLE_AFTER)

    def test_never_active_is_unattended_since_the_board_was_created(self) -> None:
        assert unattended(NOW, None, CREATED) == Unattended(since=CREATED)

    def test_an_empty_board_created_now_is_unattended_at_once(self) -> None:
        assert unattended(NOW, None, NOW) == Unattended(NOW)

    def test_agent_activity_5_hours_ago_is_attended(self) -> None:
        assert unattended(NOW, NOW - timedelta(hours=5), CREATED) is None

    def test_agent_activity_7_hours_ago_is_unattended_since_then(self) -> None:
        last = NOW - timedelta(hours=7)

        assert unattended(NOW, last, CREATED) == Unattended(last)

    def test_exactly_6_hours_is_not_unattended_yet(self) -> None:
        assert unattended(NOW, NOW - IDLE_AFTER, CREATED) is None


@pytest.mark.unit
class TestLate:
    def test_waits_over_2_hours_oldest_first(self) -> None:
        waits = (
            Wait(3, "K3", NOW - timedelta(hours=2, minutes=1)),
            Wait(1, "K1", NOW - timedelta(hours=4)),
            Wait(2, "K2", NOW - timedelta(hours=1)),
        )

        assert late(NOW, waits) == (waits[1], waits[0])

    def test_a_wait_of_exactly_2_hours_is_not_late_yet(self) -> None:
        assert late(NOW, (Wait(1, "K1", NOW - UNATTENDED_AFTER),)) == ()

    def test_the_same_moment_orders_by_id(self) -> None:
        since = NOW - timedelta(hours=3)

        assert late(NOW, (Wait(9, "K9", since), Wait(4, "K4", since))) == (
            Wait(4, "K4", since),
            Wait(9, "K9", since),
        )


@pytest.mark.unit
class TestUnansweredFor:
    """K346: the card's "No agent reply for ..." badge."""

    def test_a_person_spoke_last_over_2_hours_ago(self) -> None:
        assert unanswered_for(ASKED, NOW) == timedelta(hours=3)

    def test_exactly_2_hours_is_not_yet(self) -> None:
        card = replace(ASKED, last_activity_at=NOW - UNATTENDED_AFTER)

        assert unanswered_for(card, NOW) is None

    def test_a_stalled_card_has_its_own_badge(self) -> None:
        assert unanswered_for(replace(ASKED, stalled=True), NOW) is None

    def test_a_card_that_does_not_wait(self) -> None:
        assert unanswered_for(replace(ASKED, newest_actor="agent"), NOW) is None


@pytest.mark.unit
class TestNextChange:
    """K180: time alone moves the rule, with no write to move the board's
    version, so the open board asks again at the first crossing."""

    def test_the_first_wait_to_cross_2_hours(self) -> None:
        waits = [
            Wait(1, "K1", NOW - timedelta(minutes=30)),
            Wait(2, "K2", NOW - timedelta(minutes=90)),
        ]

        assert next_change(NOW, waits, NOW) == NOW + timedelta(minutes=30)

    def test_waits_already_over_2_hours_are_behind_it(self) -> None:
        waits = [Wait(1, "K1", NOW - timedelta(hours=3)), Wait(2, "K2", NOW - timedelta(hours=1))]

        assert next_change(NOW, waits, NOW) == NOW + timedelta(hours=1)

    def test_the_last_agent_entry_crossing_6_hours(self) -> None:
        last = NOW - timedelta(hours=5)

        assert next_change(NOW, [Wait(1, "K1", NOW)], last) == NOW + timedelta(hours=1)

    def test_already_idle_or_never_active_names_only_the_waits(self) -> None:
        wait = Wait(1, "K1", NOW - timedelta(hours=1))

        assert next_change(NOW, [wait], NOW - timedelta(hours=7)) == NOW + timedelta(hours=1)
        assert next_change(NOW, [wait], None) == NOW + timedelta(hours=1)

    def test_nothing_ahead_is_none(self) -> None:
        assert next_change(NOW, [Wait(1, "K1", NOW - UNATTENDED_AFTER)], None) is None
        assert next_change(NOW, [], NOW - IDLE_AFTER) is None

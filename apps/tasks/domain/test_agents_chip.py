from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from apps.tasks.domain.agents_chip import AgentsChip, ChipCard, agents_chip, refresh_at
from apps.tasks.domain.board_summaries import BoardSummary
from apps.tasks.domain.unattended import Unattended, Wait

NOW = datetime(2026, 11, 12, 20, 0, tzinfo=UTC)
ATTENDED = BoardSummary(
    board_id=1,
    board_name="Sales",
    version="v",
    cursor=0,
    columns=(),
    attention=(),
    attention_more=0,
    last_agent_activity_at=NOW - timedelta(hours=1),
    unattended=None,
    changes_at=NOW + timedelta(hours=5),
)


def idle_for(ago: timedelta) -> BoardSummary:
    since = NOW - ago
    return replace(ATTENDED, last_agent_activity_at=since, unattended=Unattended(since))


def waiting(*task_ids: int, ago: timedelta = timedelta(hours=2, minutes=40)) -> tuple[Wait, ...]:
    return tuple(Wait(task_id, f"K{task_id}", NOW - ago) for task_id in task_ids)


@pytest.mark.unit
class TestAgentsChip:
    def test_attended_board_says_when_agents_last_ran(self) -> None:
        # K336: the chip is always there; while agents attend the board it
        # names their last run and offers only "Keep it running".
        summary = replace(ATTENDED, last_agent_activity_at=NOW - timedelta(minutes=12, seconds=30))

        assert agents_chip(summary, NOW) == AgentsChip(
            state="active",
            dismiss_key="",
            label="Agents ran 12 min ago",
            heading="Agents are running",
            body=(
                "An agent last worked on this board 12 min ago. Keep it running sets up "
                "a routine so your agents keep picking up cards."
            ),
            dismiss="",
        )

    @pytest.mark.parametrize(
        ("ago", "label", "body_start"),
        [
            (
                timedelta(seconds=59),
                "Agents ran just now",
                "An agent worked on this board just now.",
            ),
            (
                timedelta(minutes=1),
                "Agents ran 1 min ago",
                "An agent last worked on this board 1 min ago.",
            ),
            (
                timedelta(minutes=59, seconds=59),
                "Agents ran 59 min ago",
                "An agent last worked on this board 59 min ago.",
            ),
            (
                timedelta(hours=1),
                "Agents ran 1 h ago",
                "An agent last worked on this board 1 h ago.",
            ),
            (
                timedelta(hours=5, minutes=59),
                "Agents ran 5 h ago",
                "An agent last worked on this board 5 h ago.",
            ),
        ],
    )
    def test_last_run_in_minutes_then_hours(
        self, ago: timedelta, label: str, body_start: str
    ) -> None:
        chip = agents_chip(replace(ATTENDED, last_agent_activity_at=NOW - ago), NOW)

        assert chip is not None
        assert chip.label == label
        assert chip.body.startswith(body_start + " Keep it running")

    def test_no_chip_for_a_summary_with_no_rule_and_no_run(self) -> None:
        # The rule never says "attended" for a board no agent ran on (it is
        # idle since its creation); a summary built by hand still gets no chip.
        assert agents_chip(replace(ATTENDED, last_agent_activity_at=None), NOW) is None

    def test_a_card_waiting_does_not_make_running_agents_idle(self) -> None:
        # K346: agents ran 1 min ago while a card waited 2 h 40 min for an
        # agent. The chip stays active and never says "idle"; the card is
        # named in the popover's secondary line only.
        summary = replace(
            ATTENDED,
            last_agent_activity_at=NOW - timedelta(minutes=1),
            waiting_for_agent=waiting(9),
        )

        chip = agents_chip(summary, NOW)

        assert chip is not None
        assert (chip.state, chip.label) == ("active", "Agents ran 1 min ago")
        assert "idle" not in f"{chip.label} {chip.heading} {chip.body}".lower()
        assert (chip.waiting, chip.cards) == ("1 card waiting for an agent:", (ChipCard(9, "K9"),))

    def test_the_line_counts_the_cards_the_summary_left_out(self) -> None:
        summary = replace(ATTENDED, waiting_for_agent=waiting(9, 7), waiting_for_agent_more=3)

        chip = agents_chip(summary, NOW)

        assert chip is not None
        assert chip.waiting == "5 cards waiting for an agent:"
        assert chip.cards == (ChipCard(9, "K9"), ChipCard(7, "K7"))

    def test_an_idle_board_lists_its_waiting_cards_too(self) -> None:
        summary = replace(idle_for(timedelta(hours=7)), waiting_for_agent=waiting(3))

        chip = agents_chip(summary, NOW)

        assert chip is not None
        assert (chip.state, chip.waiting, chip.cards) == (
            "idle",
            "1 card waiting for an agent:",
            (ChipCard(3, "K3"),),
        )

    def test_agents_off_has_no_waiting_line(self) -> None:
        # The onboarding popover stays as it is (Design v2, K346).
        summary = replace(
            ATTENDED,
            last_agent_activity_at=None,
            unattended=Unattended(NOW),
            waiting_for_agent=waiting(3),
        )

        chip = agents_chip(summary, NOW)

        assert chip is not None
        assert (chip.state, chip.waiting, chip.cards) == ("off", "", ())

    def test_no_agent_activity_for_hours(self) -> None:
        summary = idle_for(timedelta(hours=7, minutes=20))

        assert agents_chip(summary, NOW) == AgentsChip(
            state="idle",
            dismiss_key=f"idle:{(NOW - timedelta(hours=7, minutes=20)).isoformat()}",
            label="No update · 7 h",
            heading="No agent has worked here for 7 hours",
            body=(
                "Start your agents and they pick up the cards in their stages, "
                "or give them new ones."
            ),
            dismiss="Dismiss",
        )

    @pytest.mark.parametrize(
        ("ago", "label", "heading"),
        [
            (timedelta(days=1, hours=2), "No update · 1 d", "for 1 day"),
            (timedelta(days=3), "No update · 3 d", "for 3 days"),
        ],
    )
    def test_no_agent_activity_for_days(self, ago: timedelta, label: str, heading: str) -> None:
        chip = agents_chip(idle_for(ago), NOW)

        assert chip is not None
        assert chip.label == label
        assert chip.heading == f"No agent has worked here {heading}"

    def test_a_board_no_agent_ever_worked_on_has_its_agents_off(self) -> None:
        created = NOW - timedelta(minutes=1)
        summary = replace(
            ATTENDED,
            last_agent_activity_at=None,
            unattended=Unattended(created),
        )

        assert agents_chip(summary, NOW) == AgentsChip(
            state="off",
            dismiss_key=f"idle:{created.isoformat()}",
            label="Agents off",
            heading="Turn on your agents",
            body=(
                "Agents haven't worked on this board yet. Send one message to your AI "
                "and it schedules a routine that works the cards for you."
            ),
            dismiss="Later",
        )


@pytest.mark.unit
class TestRefreshAt:
    """The chip's words count time, so the open board asks again when they
    would change, besides when the rule would (BoardSummary.changes_at)."""

    def test_without_a_chip_only_the_rule_crossing(self) -> None:
        summary = replace(ATTENDED, last_agent_activity_at=None)

        assert refresh_at(summary, NOW) == ATTENDED.changes_at
        assert refresh_at(replace(summary, changes_at=None), NOW) is None

    def test_a_last_run_under_an_hour_at_the_next_minute(self) -> None:
        # K336: "Agents ran 12 min ago" turns to 13 min at the minute.
        summary = replace(ATTENDED, last_agent_activity_at=NOW - timedelta(minutes=12, seconds=20))

        assert refresh_at(summary, NOW) == NOW + timedelta(seconds=40)

    def test_a_last_run_of_hours_at_the_next_hour(self) -> None:
        summary = replace(ATTENDED, last_agent_activity_at=NOW - timedelta(hours=1, minutes=15))

        assert refresh_at(summary, NOW) == NOW + timedelta(minutes=45)

    def test_idle_under_a_day_at_the_next_hour(self) -> None:
        summary = idle_for(timedelta(hours=7, minutes=20))

        assert refresh_at(summary, NOW) == NOW + timedelta(minutes=40)

    def test_over_a_day_at_the_next_day(self) -> None:
        summary = idle_for(timedelta(days=2, hours=1))

        assert refresh_at(replace(summary, changes_at=None), NOW) == NOW + timedelta(hours=23)

    def test_the_rule_crossing_when_it_comes_first(self) -> None:
        summary = idle_for(timedelta(hours=7, minutes=20))
        soon = NOW + timedelta(minutes=5)

        assert refresh_at(replace(summary, changes_at=soon), NOW) == soon

    def test_agents_off_says_no_time(self) -> None:
        summary = replace(
            ATTENDED,
            last_agent_activity_at=None,
            unattended=Unattended(NOW - timedelta(days=3)),
            changes_at=None,
        )

        assert refresh_at(summary, NOW) is None

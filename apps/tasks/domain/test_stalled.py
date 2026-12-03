from datetime import UTC, datetime, timedelta

import pytest

from apps.tasks.domain.stalled import STALLED_AFTER, idle_label, is_stalled, no_reply_label
from apps.tasks.domain.statuses import AgentStatus

NOW = datetime(2026, 11, 6, 14, 35, tzinfo=UTC)
WORKING = (AgentStatus.WORKING,)


@pytest.mark.unit
class TestIsStalled:
    def test_the_limit_is_thirty_minutes(self) -> None:
        assert timedelta(minutes=30) == STALLED_AFTER

    def test_a_working_agent_quiet_for_30_01_is_stalled(self) -> None:
        last = NOW - timedelta(minutes=30, seconds=1)

        assert is_stalled(WORKING, last, NOW) is True

    def test_a_working_agent_quiet_for_29_59_is_not(self) -> None:
        last = NOW - timedelta(minutes=29, seconds=59)

        assert is_stalled(WORKING, last, NOW) is False

    def test_exactly_30_minutes_is_not_yet(self) -> None:
        assert is_stalled(WORKING, NOW - STALLED_AFTER, NOW) is False

    @pytest.mark.parametrize("status", [AgentStatus.NONE, AgentStatus.STOPPED, AgentStatus.ERROR])
    def test_only_working_counts(self, status: AgentStatus) -> None:
        assert is_stalled((status,), NOW - timedelta(hours=5), NOW) is False

    def test_one_working_agent_among_others_is_enough(self) -> None:
        statuses = (AgentStatus.STOPPED, AgentStatus.WORKING)

        assert is_stalled(statuses, NOW - timedelta(hours=1), NOW) is True

    def test_no_agent_is_never_stalled(self) -> None:
        assert is_stalled((), NOW - timedelta(hours=1), NOW) is False

    def test_a_task_without_timeline_is_not_stalled(self) -> None:
        assert is_stalled(WORKING, None, NOW) is False

    def test_reads_a_generator_of_statuses(self) -> None:
        assert is_stalled(iter(WORKING), NOW - timedelta(hours=1), NOW) is True


@pytest.mark.unit
class TestIdleLabel:
    @pytest.mark.parametrize(
        ("idle", "label"),
        [
            (timedelta(minutes=34, seconds=59), "No activity for 34 min"),
            (timedelta(minutes=59, seconds=59), "No activity for 59 min"),
            (timedelta(minutes=60), "No activity for 1 h"),
            (timedelta(hours=1, minutes=12, seconds=30), "No activity for 1 h 12 min"),
            (timedelta(days=1, minutes=5), "No activity for 24 h 5 min"),
        ],
    )
    def test_whole_minutes_then_hours(self, idle: timedelta, label: str) -> None:
        assert idle_label(idle) == label


@pytest.mark.unit
class TestNoReplyLabel:
    """K346: a card waiting for an agent's reply over 2 h."""

    @pytest.mark.parametrize(
        ("waited", "label"),
        [
            (timedelta(hours=2, minutes=40, seconds=59), "No agent reply for 2 h 40 min"),
            (timedelta(hours=3), "No agent reply for 3 h"),
            (timedelta(days=1, hours=2, minutes=5), "No agent reply for 26 h 5 min"),
        ],
    )
    def test_whole_hours_and_minutes(self, waited: timedelta, label: str) -> None:
        assert no_reply_label(waited) == label

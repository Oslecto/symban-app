from datetime import UTC, datetime, timedelta, timezone

import pytest

from apps.integrations.domain.entities import GroupedDone
from apps.integrations.domain.exceptions import MoveColumnGone
from apps.integrations.domain.grouping import (
    ALREADY_CLOSED,
    ALREADY_OPEN,
    IGNORED_BY_RULES,
    NO_OPEN_TASK,
    NO_TASK,
    TASK_ARCHIVED,
    Decision,
    DeliveryEffect,
    GroupedTask,
    decide,
    decide_move,
    event_comment,
    grouped_task,
    moved_comment,
    occurrence_comment,
    reopened_comment,
)
from apps.integrations.domain.rules import Action


@pytest.mark.unit
class TestGroupedTask:
    def test_no_task_is_none(self) -> None:
        assert grouped_task(found=False, archived=False, closed=False) is GroupedTask.NONE

    @pytest.mark.parametrize("closed", [True, False])
    def test_an_archived_task_counts_as_none(self, closed: bool) -> None:
        found = grouped_task(found=True, archived=True, closed=closed)

        assert found is GroupedTask.NONE

    def test_a_closed_task_is_done(self) -> None:
        assert grouped_task(found=True, archived=False, closed=True) is GroupedTask.DONE

    def test_any_other_task_is_open(self) -> None:
        assert grouped_task(found=True, archived=False, closed=False) is GroupedTask.OPEN


@pytest.mark.unit
class TestDecideCreate:
    @pytest.mark.parametrize("done", list(GroupedDone))
    def test_without_a_live_task_it_creates(self, done: GroupedDone) -> None:
        assert decide(Action.CREATE, GroupedTask.NONE, done) == Decision(DeliveryEffect.CREATED)

    @pytest.mark.parametrize("done", list(GroupedDone))
    def test_an_open_task_gets_a_comment(self, done: GroupedDone) -> None:
        assert decide(Action.CREATE, GroupedTask.OPEN, done) == Decision(DeliveryEffect.COMMENTED)

    def test_a_done_task_is_reopened_by_default(self) -> None:
        found = decide(Action.CREATE, GroupedTask.DONE, GroupedDone.REOPEN)

        assert found == Decision(DeliveryEffect.REOPENED)

    def test_a_done_task_starts_a_new_one_when_asked(self) -> None:
        found = decide(Action.CREATE, GroupedTask.DONE, GroupedDone.NEW)

        assert found == Decision(DeliveryEffect.CREATED)


@pytest.mark.unit
@pytest.mark.parametrize("done", list(GroupedDone))
class TestDecideTheOtherActions:
    def test_comment_comments_on_an_open_task_only(self, done: GroupedDone) -> None:
        assert decide(Action.COMMENT, GroupedTask.OPEN, done) == Decision(DeliveryEffect.COMMENTED)
        assert decide(Action.COMMENT, GroupedTask.DONE, done) == Decision(None, NO_OPEN_TASK)
        assert decide(Action.COMMENT, GroupedTask.NONE, done) == Decision(None, NO_OPEN_TASK)

    def test_close_closes_an_open_task(self, done: GroupedDone) -> None:
        assert decide(Action.CLOSE, GroupedTask.OPEN, done) == Decision(DeliveryEffect.CLOSED)
        assert decide(Action.CLOSE, GroupedTask.DONE, done) == Decision(None, ALREADY_CLOSED)
        assert decide(Action.CLOSE, GroupedTask.NONE, done) == Decision(None, NO_TASK)

    def test_reopen_reopens_a_closed_task(self, done: GroupedDone) -> None:
        assert decide(Action.REOPEN, GroupedTask.DONE, done) == Decision(DeliveryEffect.REOPENED)
        assert decide(Action.REOPEN, GroupedTask.OPEN, done) == Decision(None, ALREADY_OPEN)
        assert decide(Action.REOPEN, GroupedTask.NONE, done) == Decision(None, NO_TASK)

    @pytest.mark.parametrize("state", list(GroupedTask))
    def test_ignore_does_nothing(self, done: GroupedDone, state: GroupedTask) -> None:
        assert decide(Action.IGNORE, state, done) == Decision(None, IGNORED_BY_RULES)


@pytest.mark.unit
class TestComments:
    def test_name_the_occurrence(self) -> None:
        assert occurrence_comment("Disk full") == "New occurrence: Disk full"
        assert reopened_comment("Disk full") == "Reopened by a new occurrence: Disk full"

    def test_an_untitled_occurrence_still_reads_well(self) -> None:
        assert occurrence_comment("") == "New occurrence."
        assert reopened_comment("") == "Reopened by a new occurrence."

    def test_an_event_names_what_happened(self) -> None:
        assert event_comment("resolved", "PYTHON-Y: Error") == "Resolved: PYTHON-Y: Error"
        assert event_comment("", "PYTHON-Y: Error") == "Updated: PYTHON-Y: Error"
        assert event_comment("closed", "") == "Closed."


# The onboarding board (K326): Signed up → Agent connected → First card → Active.
COLUMNS = ((99, "Signed up"), (100, "Agent connected"), (101, "First card"), (102, "Active"))


@pytest.mark.unit
class TestDecideMove:
    def test_a_task_in_an_earlier_column_moves_forward(self) -> None:
        found = decide_move(found=True, archived=False, task_column=99, target=101, columns=COLUMNS)

        assert found == Decision(DeliveryEffect.MOVED)

    @pytest.mark.parametrize("task_column", [101, 102])
    def test_a_task_at_or_past_the_column_stays(self, task_column: int) -> None:
        found = decide_move(
            found=True, archived=False, task_column=task_column, target=101, columns=COLUMNS
        )

        assert found == Decision(None, "Already at or past First card.")

    def test_without_a_task_it_creates_one_in_the_column(self) -> None:
        found = decide_move(
            found=False, archived=False, task_column=None, target=100, columns=COLUMNS
        )

        assert found == Decision(DeliveryEffect.CREATED)

    def test_an_archived_task_is_left_alone(self) -> None:
        found = decide_move(found=True, archived=True, task_column=99, target=101, columns=COLUMNS)

        assert found == Decision(None, TASK_ARCHIVED)

    def test_a_column_no_longer_on_the_board_fails(self) -> None:
        with pytest.raises(MoveColumnGone, match=r"^The rule's column no longer exists\.$"):
            decide_move(found=True, archived=False, task_column=99, target=7, columns=COLUMNS)

    def test_forward_follows_the_columns_current_order(self) -> None:
        reordered = (COLUMNS[2], COLUMNS[0], COLUMNS[1], COLUMNS[3])

        found = decide_move(
            found=True, archived=False, task_column=101, target=100, columns=reordered
        )

        assert found == Decision(DeliveryEffect.MOVED)


@pytest.mark.unit
class TestMovedComment:
    def test_names_the_event_and_when_it_happened_in_utc(self) -> None:
        at = datetime(2026, 11, 22, 13, 0, tzinfo=timezone(timedelta(hours=-3)))

        assert moved_comment("agent_connected", at) == "agent_connected on 2026-11-22 16:00 UTC"

    def test_an_event_without_a_name_still_reads_well(self) -> None:
        at = datetime(2026, 11, 22, 16, 0, tzinfo=UTC)

        assert moved_comment("", at) == "Moved on 2026-11-22 16:00 UTC"

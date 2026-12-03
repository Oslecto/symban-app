from uuid import UUID

import pytest

from apps.dispatches.domain.events import (
    WAKE_UP_EVENTS,
    DispatchEvent,
    SubjectKind,
    change_event_id,
    event_id,
)


@pytest.mark.unit
class TestEventId:
    def test_is_the_same_uuid_for_the_same_event_and_activity(self) -> None:
        first = event_id(DispatchEvent.TASK_ASSIGNED, 41)

        assert first == event_id(DispatchEvent.TASK_ASSIGNED, 41)
        assert str(UUID(first)) == first

    def test_differs_by_activity_and_by_event(self) -> None:
        ids = {
            event_id(DispatchEvent.TASK_ASSIGNED, 41),
            event_id(DispatchEvent.TASK_ASSIGNED, 42),
            event_id(DispatchEvent.APPROVAL_ANSWERED, 41),
        }

        assert len(ids) == 3

    def test_is_pinned_so_receivers_can_dedupe_across_releases(self) -> None:
        # The id is a contract with receivers: changing the derivation would
        # make every replay after a deploy look like a new event.
        assert event_id(DispatchEvent.TASK_ASSIGNED, 41) == EXPECTED_ID


EXPECTED_ID = "c41508f6-8862-5949-966a-572f75811e80"


@pytest.mark.unit
class TestChangeEventId:
    def test_is_the_same_uuid_for_the_same_change(self) -> None:
        first = change_event_id(DispatchEvent.BOARD_RENAMED, SubjectKind.BOARD, 5, 3)

        assert first == change_event_id(DispatchEvent.BOARD_RENAMED, SubjectKind.BOARD, 5, 3)
        assert str(UUID(first)) == first

    def test_differs_by_revision_subject_kind_and_event(self) -> None:
        ids = {
            change_event_id(DispatchEvent.BOARD_RENAMED, SubjectKind.BOARD, 5, 3),
            change_event_id(DispatchEvent.BOARD_RENAMED, SubjectKind.BOARD, 5, 4),
            change_event_id(DispatchEvent.BOARD_RENAMED, SubjectKind.BOARD, 6, 3),
            change_event_id(DispatchEvent.BOARD_RENAMED, SubjectKind.COLUMN, 5, 3),
            change_event_id(DispatchEvent.BOARD_COLUMNS_REORDERED, SubjectKind.BOARD, 5, 3),
        }

        assert len(ids) == 5

    def test_never_collides_with_a_timeline_event_id(self) -> None:
        assert change_event_id(DispatchEvent.TASK_ASSIGNED, SubjectKind.BOARD, 41, 0) != event_id(
            DispatchEvent.TASK_ASSIGNED, 41
        )

    def test_is_pinned_so_receivers_can_dedupe_across_releases(self) -> None:
        assert (
            change_event_id(DispatchEvent.BOARD_RENAMED, SubjectKind.BOARD, 5, 3)
            == EXPECTED_CHANGE_ID
        )


@pytest.mark.unit
class TestWakeUpEvents:
    def test_are_the_three_pre_workspace_events_and_the_mention(self) -> None:
        assert {e.value for e in WAKE_UP_EVENTS} == {
            "task.assigned",
            "task.entered_trigger_column",
            "approval.answered",
            "task.mentioned",
        }


EXPECTED_CHANGE_ID = "1d7a5b63-37b4-5eef-9eeb-02bdb3270433"

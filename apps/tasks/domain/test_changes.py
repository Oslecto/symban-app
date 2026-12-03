from datetime import UTC, datetime, timedelta

import pytest

from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.changes import (
    MAX_CHANGE_TEXT,
    SETTLING_WINDOW,
    Change,
    ChangedTask,
    change_json,
    clip_text,
    clipped_entry_json,
    settled_count,
)
from apps.tasks.domain.timeline import ActivityEntry, agent_author, entry_json

NOW = datetime(2026, 11, 6, 19, 40, tzinfo=UTC)
OLD = NOW - SETTLING_WINDOW - timedelta(microseconds=1)
FRESH = NOW - SETTLING_WINDOW + timedelta(microseconds=1)


@pytest.mark.unit
class TestSettledCount:
    def test_counts_the_leading_entries_older_than_the_window(self) -> None:
        assert settled_count([OLD, OLD, FRESH], NOW) == 2

    def test_stops_at_the_first_fresh_entry_even_with_old_ones_after_it(self) -> None:
        # An older entry after a fresh one may still have a lower-id neighbour
        # committing late, so the cursor never jumps over the fresh one.
        assert settled_count([OLD, FRESH, OLD], NOW) == 1

    def test_an_entry_exactly_at_the_window_is_settled(self) -> None:
        assert settled_count([NOW - SETTLING_WINDOW], NOW) == 1

    def test_is_zero_when_the_first_is_fresh_or_there_are_none(self) -> None:
        assert settled_count([FRESH, OLD], NOW) == 0
        assert settled_count([], NOW) == 0

    def test_the_window_is_ten_seconds(self) -> None:
        assert timedelta(seconds=10) == SETTLING_WINDOW


@pytest.mark.unit
class TestClipText:
    def test_keeps_a_text_up_to_the_limit(self) -> None:
        text = "a" * MAX_CHANGE_TEXT

        assert clip_text(text) == (text, False)

    def test_cuts_a_longer_text_and_says_so(self) -> None:
        assert clip_text("a" * MAX_CHANGE_TEXT + "b") == ("a" * MAX_CHANGE_TEXT, True)

    def test_the_limit_is_280(self) -> None:
        assert MAX_CHANGE_TEXT == 280


@pytest.mark.unit
class TestChangeJson:
    def test_is_the_entry_with_its_task_and_the_text_clipped(self) -> None:
        entry = ActivityEntry(
            id=7,
            kind=ActivityKind.COMMENT,
            author=agent_author(3, "Design", "olive"),
            text="x" * (MAX_CHANGE_TEXT + 1),
            payload={"source": "mcp"},
            created_at=NOW,
        )
        task = ChangedTask(
            id=116, key="K66", title="List changes", column_id=9, column_name="Build", archived=True
        )

        assert change_json(Change(entry=entry, task=task)) == {
            "id": 7,
            "kind": "comment",
            "task": {
                "id": 116,
                "key": "K66",
                "title": "List changes",
                "column": {"id": 9, "name": "Build"},
                "archived": True,
            },
            "actor": {"kind": "agent", "id": 3, "name": "Design"},
            "text": "x" * MAX_CHANGE_TEXT,
            "text_truncated": True,
            "payload": {"source": "mcp"},
            "created_at": "2026-11-06T19:40:00+00:00",
        }


def _comment(text: str) -> ActivityEntry:
    return ActivityEntry(
        id=7,
        kind=ActivityKind.COMMENT,
        author=agent_author(3, "Design", "olive"),
        text=text,
        payload={"source": "mcp"},
        created_at=NOW,
    )


@pytest.mark.unit
class TestClippedEntryJson:
    def test_cuts_a_long_text_and_flags_it(self) -> None:
        assert clipped_entry_json(_comment("x" * (MAX_CHANGE_TEXT + 1))) == {
            "id": 7,
            "kind": "comment",
            "actor": {"kind": "agent", "id": 3, "name": "Design"},
            "text": "x" * MAX_CHANGE_TEXT,
            "payload": {"source": "mcp"},
            "created_at": "2026-11-06T19:40:00+00:00",
            "text_truncated": True,
        }

    def test_a_text_up_to_the_limit_is_the_entry_as_is_without_the_flag(self) -> None:
        entry = _comment("x" * MAX_CHANGE_TEXT)

        assert clipped_entry_json(entry) == entry_json(entry)

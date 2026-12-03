from datetime import UTC, datetime, timedelta

import pytest

from apps.tasks.domain.answered import (
    EPOCH,
    AnsweredKey,
    decode_cursor,
    encode_cursor,
    next_key,
    start_key,
)
from apps.tasks.domain.changes import SETTLING_WINDOW
from apps.tasks.domain.exceptions import InvalidWaitingQuery

AT = datetime(2026, 11, 6, 15, 42, 10, 123456, tzinfo=UTC)


@pytest.mark.unit
class TestCursor:
    def test_round_trips_a_key(self) -> None:
        key = AnsweredKey(AT, 29)

        assert decode_cursor(encode_cursor(key)) == key

    def test_is_url_safe_text_without_padding(self) -> None:
        cursor = encode_cursor(AnsweredKey(AT, 29))

        assert cursor.isascii() and "=" not in cursor and "+" not in cursor and "/" not in cursor

    @pytest.mark.parametrize(
        "cursor",
        [
            "",
            "not base64!",
            "e30",  # {}
            "eyJ0IjoiMjAyNiIsImlkIjoieCJ9",  # {"t":"2026","id":"x"}
            "eyJ0Ijoibm9wZSIsImlkIjoxfQ",  # {"t":"nope","id":1}
            "eyJ0IjoiMjAyNi0xMS0wNlQxNTo0MjoxMCIsImlkIjoyOX0",  # no offset: not ours
            "WzFd",  # [1]
        ],
    )
    def test_rejects_a_cursor_we_did_not_issue(self, cursor: str) -> None:
        with pytest.raises(InvalidWaitingQuery, match=r"^Invalid cursor\.$"):
            decode_cursor(cursor)


@pytest.mark.unit
class TestStartKey:
    def test_with_neither_starts_at_the_beginning(self) -> None:
        assert start_key(None, None) == AnsweredKey(EPOCH, 0)

    def test_since_includes_answers_at_that_instant(self) -> None:
        # id 0 sorts before every request: answered_at >= since.
        assert start_key("2026-11-06T15:42:10.123456+00:00", None) == AnsweredKey(AT, 0)

    def test_since_accepts_z_and_reads_a_date_without_offset_as_utc(self) -> None:
        assert start_key("2026-11-06T15:42:10.123456Z", None) == AnsweredKey(AT, 0)
        assert start_key("2026-11-06T15:42:10.123456", None) == AnsweredKey(AT, 0)

    def test_a_cursor_continues_after_its_key(self) -> None:
        assert start_key(None, encode_cursor(AnsweredKey(AT, 29))) == AnsweredKey(AT, 29)

    def test_rejects_since_that_is_not_a_date(self) -> None:
        with pytest.raises(InvalidWaitingQuery, match=r"^Invalid since\.$"):
            start_key("yesterday", None)

    def test_rejects_both(self) -> None:
        with pytest.raises(InvalidWaitingQuery, match=r"^Give since or cursor, not both\.$"):
            start_key("2026-11-06T15:42:10Z", encode_cursor(AnsweredKey(AT, 1)))


@pytest.mark.unit
class TestNextKey:
    def test_moves_to_the_last_settled_key_before_a_fresh_one(self) -> None:
        now = AT + SETTLING_WINDOW
        keys = [AnsweredKey(AT, 1), AnsweredKey(AT, 2), AnsweredKey(AT + timedelta(seconds=1), 3)]

        assert next_key(AnsweredKey(EPOCH, 0), keys, now) == AnsweredKey(AT, 2)

    def test_stays_at_the_start_when_the_first_is_fresh_or_there_are_none(self) -> None:
        start = AnsweredKey(EPOCH, 0)

        assert next_key(start, [AnsweredKey(AT, 1)], AT) == start
        assert next_key(start, [], AT) == start

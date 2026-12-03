from datetime import UTC, datetime

import pytest

from apps.boards.domain.watch import WATCH_LIMIT, key_matches, retry_after, watcher_name

HMAC_KEY = "hmac-key-for-tests"


@pytest.mark.unit
class TestKeyMatches:
    def test_the_stored_key_matches(self) -> None:
        assert key_matches("abc-DEF_123", "abc-DEF_123") is True

    def test_another_key_does_not(self) -> None:
        assert key_matches("abc-DEF_123", "abc-DEF_124") is False

    def test_a_board_without_a_key_matches_nothing(self) -> None:
        assert key_matches(None, "") is False

    def test_a_key_with_non_ascii_characters_is_a_mismatch_not_an_error(self) -> None:
        # hmac.compare_digest raises TypeError on non-ASCII str; a URL can
        # carry any percent-encoded character.
        assert key_matches("abc", "ábc") is False


@pytest.mark.unit
class TestWatcherName:
    def test_names_one_connection_and_board_without_the_ip_in_clear(self) -> None:
        name = watcher_name(HMAC_KEY, "203.0.113.7", 12)

        assert name.startswith("watch:")
        assert "203.0.113.7" not in name
        assert name == watcher_name(HMAC_KEY, "203.0.113.7", 12)

    def test_another_ip_or_board_is_another_counter(self) -> None:
        name = watcher_name(HMAC_KEY, "203.0.113.7", 12)

        others = {
            watcher_name(HMAC_KEY, "203.0.113.8", 12),
            watcher_name(HMAC_KEY, "203.0.113.7", 13),
        }

        assert len(others) == 2
        assert name not in others

    def test_an_ipv6_slash_64_is_one_connection(self) -> None:
        assert watcher_name(HMAC_KEY, "2001:db8::1", 1) == watcher_name(
            HMAC_KEY, "2001:db8::ffff:1", 1
        )


@pytest.mark.unit
class TestRetryAfter:
    def test_six_a_minute(self) -> None:
        assert (WATCH_LIMIT.limit, WATCH_LIMIT.window.total_seconds()) == (6, 60)

    def test_is_the_seconds_left_in_the_window(self) -> None:
        assert retry_after(datetime(2026, 11, 20, 12, 0, 15, tzinfo=UTC)) == 45

    def test_is_a_whole_window_at_its_start(self) -> None:
        assert retry_after(datetime(2026, 11, 20, 12, 0, 0, tzinfo=UTC)) == 60

import pytest

from apps.tasks.domain.keys import board_task_key, display_title, subtask_key


@pytest.mark.unit
class TestKeys:
    def test_a_board_task_key_is_the_prefix_and_the_number(self) -> None:
        assert board_task_key("K", 72) == "K72"

    def test_a_subtask_key_is_the_parent_key_dot_the_number(self) -> None:
        assert subtask_key("K72", 2) == "K72.2"


@pytest.mark.unit
class TestDisplayTitle:
    """K68: an older card's title often starts with its own key, which the
    screen already shows before the title."""

    @pytest.mark.parametrize(
        ("key", "title", "shown"),
        [
            ("K66", "K66 — List changes", "List changes"),
            ("K38", "K38 - Live board", "Live board"),
            ("K54.1", "K54.1 \u2013 Link", "Link"),
            ("K66", "List changes", "List changes"),
            ("K66", "K67 — Another card's key", "K67 — Another card's key"),
            ("K6", "K66 — Longer number", "K66 — Longer number"),
            ("K66", "K66", "K66"),
            ("K66", "K66 —", "K66 —"),
        ],
    )
    def test_drops_only_the_cards_own_key_and_its_dash(
        self, key: str, title: str, shown: str
    ) -> None:
        assert display_title(key, title) == shown

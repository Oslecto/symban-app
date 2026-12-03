import pytest

from apps.tasks.domain.person_mentions import is_unseen


@pytest.mark.unit
class TestIsUnseen:
    def test_everything_is_unseen_before_the_first_look(self) -> None:
        assert is_unseen(1, None) is True

    def test_a_mention_after_the_cursor_is_unseen(self) -> None:
        assert is_unseen(8, 7) is True

    def test_the_cursor_and_what_came_before_are_seen(self) -> None:
        assert (is_unseen(7, 7), is_unseen(6, 7)) == (False, False)

import pytest

from apps.tasks.domain.activity import (
    DEFAULT_ACTIVITY_LIMIT,
    MAX_ACTIVITY_LIMIT,
    MAX_COMMENT_LENGTH,
    activity_limit,
    normalize_comment,
    normalize_status_message,
)
from apps.tasks.domain.exceptions import InvalidActivityLimit, InvalidComment


@pytest.mark.unit
class TestNormalizeComment:
    def test_keeps_inner_line_breaks_and_trims_the_ends(self) -> None:
        assert normalize_comment("\n  Done:\n- tests\n- docs \n") == "Done:\n- tests\n- docs"

    @pytest.mark.parametrize("text", ["", "   ", "\n\t"])
    def test_rejects_an_empty_comment(self, text: str) -> None:
        with pytest.raises(InvalidComment, match=r"^A comment needs some text\.$"):
            normalize_comment(text)

    def test_rejects_a_comment_that_is_too_long(self) -> None:
        # K430: three times the old 5000.
        assert MAX_COMMENT_LENGTH == 15000
        normalize_comment("x" * MAX_COMMENT_LENGTH)

        with pytest.raises(InvalidComment, match=r"^A comment must be at most 15000 characters\.$"):
            normalize_comment("x" * (MAX_COMMENT_LENGTH + 1))

    @pytest.mark.parametrize("text", ["a\x00b", "\x00", "Done\x00 "])
    def test_rejects_a_nul_character(self, text: str) -> None:
        with pytest.raises(InvalidComment, match=r"^A comment cannot contain a NUL character\.$"):
            normalize_comment(text)


@pytest.mark.unit
class TestNormalizeStatusMessage:
    def test_is_optional(self) -> None:
        assert normalize_status_message("  ") == ""

    def test_trims_the_ends(self) -> None:
        assert normalize_status_message(" Step 2 of 3\n") == "Step 2 of 3"

    def test_rejects_a_message_that_is_too_long(self) -> None:
        with pytest.raises(
            InvalidComment, match=r"^A status message must be at most 15000 characters\.$"
        ):
            normalize_status_message("x" * (MAX_COMMENT_LENGTH + 1))


@pytest.mark.unit
class TestActivityLimit:
    def test_none_is_the_default(self) -> None:
        assert activity_limit(None) == DEFAULT_ACTIVITY_LIMIT == 200

    def test_keeps_a_limit_in_range(self) -> None:
        assert activity_limit(1) == 1

    def test_caps_at_the_maximum(self) -> None:
        assert activity_limit(MAX_ACTIVITY_LIMIT + 1) == MAX_ACTIVITY_LIMIT

    @pytest.mark.parametrize("limit", [0, -3])
    def test_rejects_less_than_one(self, limit: int) -> None:
        with pytest.raises(InvalidActivityLimit, match=r"^The limit must be at least 1\.$"):
            activity_limit(limit)

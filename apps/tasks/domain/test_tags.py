import pytest

from apps.tasks.domain.exceptions import (
    EmptyTagName,
    InvalidTagColor,
    InvalidTagName,
    TagNameTooLong,
)
from apps.tasks.domain.tags import (
    PALETTE,
    PALETTE_LABELS,
    canonical_tag_ids,
    labels_on_board,
    matches_any_label,
    next_palette_color,
    normalize_tag_name,
    palette_color,
    parse_label_ids,
)

pytestmark = pytest.mark.unit


class TestNormalizeTagName:
    def test_trims_and_collapses_inner_whitespace(self) -> None:
        assert normalize_tag_name("  P0   high \n") == "P0 high"

    def test_keeps_a_name_of_32_characters(self) -> None:
        assert normalize_tag_name("a" * 32) == "a" * 32

    @pytest.mark.parametrize("name", ["", "   ", "\n\t"])
    def test_a_blank_name_is_empty(self, name: str) -> None:
        with pytest.raises(EmptyTagName, match=r"^empty_name$"):
            normalize_tag_name(name)

    def test_a_name_over_32_characters_is_too_long(self) -> None:
        with pytest.raises(TagNameTooLong, match=r"^name_too_long$"):
            normalize_tag_name("a" * 33)

    def test_a_name_counts_after_whitespace_collapses(self) -> None:
        assert normalize_tag_name("  " + "a" * 32 + "  ") == "a" * 32

    @pytest.mark.parametrize("name", ["P0\x00", "P0\u200b"])
    def test_a_control_or_invisible_character_is_rejected(self, name: str) -> None:
        with pytest.raises(InvalidTagName, match=r"^Tag name cannot contain control"):
            normalize_tag_name(name)


def test_palette_is_the_ten_design_keys() -> None:
    assert PALETTE == (
        "violet",
        "red",
        "amber",
        "green",
        "teal",
        "blue",
        "indigo",
        "pink",
        "orange",
        "slate",
    )


class TestPaletteColor:
    @pytest.mark.parametrize("color", PALETTE)
    def test_accepts_each_palette_key(self, color: str) -> None:
        assert palette_color(color) == color

    def test_accepts_case_and_surrounding_spaces(self) -> None:
        assert palette_color("  Violet ") == "violet"

    @pytest.mark.parametrize("color", ["", "  ", "purple", "#7c3aed", "olive"])
    def test_rejects_anything_else(self, color: str) -> None:
        with pytest.raises(InvalidTagColor, match=r"^invalid_color$"):
            palette_color(color)


class TestNextPaletteColor:
    def test_starts_at_violet_and_skips_colours_already_used(self) -> None:
        assert next_palette_color(()) == "violet"
        assert next_palette_color(["violet", "red"]) == "amber"

    def test_repeats_violet_once_every_colour_is_used(self) -> None:
        assert next_palette_color(PALETTE) == "violet"

    def test_every_key_has_the_name_the_picker_shows(self) -> None:
        assert tuple(PALETTE_LABELS) == PALETTE


class TestCanonicalTagIds:
    def test_none_and_empty_mean_no_filter(self) -> None:
        assert canonical_tag_ids(None) == ()
        assert canonical_tag_ids([]) == ()

    def test_sorts_and_drops_duplicates(self) -> None:
        assert canonical_tag_ids([5, 1, 5, 3]) == (1, 3, 5)


class TestParseLabelIds:
    def test_reads_a_comma_list_and_repeated_values(self) -> None:
        assert parse_label_ids(["12,15"]) == (12, 15)
        assert parse_label_ids(["12", "15"]) == (12, 15)
        assert parse_label_ids([" 12 , 15 "]) == (12, 15)

    def test_drops_blanks_words_zero_and_duplicates(self) -> None:
        assert parse_label_ids(["", "nope", "0", "-3", "12.5", "12,12", ","]) == (12,)

    def test_ignores_unicode_digits(self) -> None:
        # K192: "٣".isdigit() is True and int("٣") is 3; "²" made int() raise.
        assert parse_label_ids(["٣", "²", "1²", "12"]) == (12,)

    def test_ignores_an_absurdly_long_token(self) -> None:
        assert parse_label_ids(["9" * 40, "4"]) == (4,)

    def test_ignores_a_unicode_digit_int_cannot_read(self) -> None:
        assert parse_label_ids(["²", "4"]) == (4,)

    def test_empty_input_is_no_filter(self) -> None:
        assert parse_label_ids([]) == ()
        assert parse_label_ids([""]) == ()


class TestLabelsOnBoard:
    def test_keeps_this_boards_ids_in_board_order(self) -> None:
        assert labels_on_board((15, 12, 99), (12, 15, 20)) == (12, 15)

    def test_a_foreign_id_and_an_empty_request_leave_nothing(self) -> None:
        assert labels_on_board((99,), (12, 15)) == ()
        assert labels_on_board((), (12, 15)) == ()


class TestMatchesAnyLabel:
    def test_no_selection_matches_every_card(self) -> None:
        assert matches_any_label((4,), ()) is True
        assert matches_any_label((), ()) is True

    def test_or_matches_a_card_that_carries_any_selected_label(self) -> None:
        assert matches_any_label((4, 9), (9, 2)) is True
        assert matches_any_label((4,), (9,)) is False
        assert matches_any_label((), (9,)) is False

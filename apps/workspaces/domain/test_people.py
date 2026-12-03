import pytest

from apps.workspaces.domain.entities import Person
from apps.workspaces.domain.people import (
    AVATAR_PALETTE,
    avatar_color,
    build_person,
    display_name,
    first_name,
    initials,
)
from core._contrast_helpers import contrast_with_white


@pytest.mark.unit
class TestDisplayName:
    def test_joins_first_and_last_name(self) -> None:
        assert display_name("Ana", "Example", "ana") == "Ana Example"

    def test_collapses_whitespace(self) -> None:
        assert display_name("  Ana ", " Maria  Example ", "ana") == "Ana Maria Example"

    def test_uses_the_first_name_alone(self) -> None:
        assert display_name("Ana", "", "ana") == "Ana"

    @pytest.mark.parametrize(("first", "last"), [("", ""), ("  ", " ")])
    def test_falls_back_to_the_username(self, first: str, last: str) -> None:
        assert display_name(first, last, "ana.example") == "ana.example"


@pytest.mark.unit
class TestInitials:
    def test_takes_first_and_last_word(self) -> None:
        assert initials("Ana Maria Example") == "AE"

    def test_uppercases(self) -> None:
        assert initials("davi sample") == "DS"

    def test_single_word_gives_one_letter(self) -> None:
        assert initials("ana.example") == "A"

    def test_keeps_accented_letters(self) -> None:
        assert initials("élan Öst") == "ÉÖ"


@pytest.mark.unit
class TestAvatarColor:
    def test_spreads_consecutive_people_over_the_palette(self) -> None:
        colors = [avatar_color(person_id) for person_id in range(len(AVATAR_PALETTE))]

        assert colors == list(AVATAR_PALETTE)

    def test_wraps_around_the_palette(self) -> None:
        assert avatar_color(len(AVATAR_PALETTE)) == AVATAR_PALETTE[0]

    def test_palette_has_several_distinct_colors(self) -> None:
        assert len(set(AVATAR_PALETTE)) == len(AVATAR_PALETTE) >= 6

    @pytest.mark.parametrize("color", AVATAR_PALETTE)
    def test_white_initials_meet_aa_contrast(self, color: str) -> None:
        # Initials are drawn in white on the avatar color (AA: 4.5:1).
        assert contrast_with_white(color) >= 4.5


@pytest.mark.unit
class TestBuildPerson:
    def test_derives_every_field_from_the_user(self) -> None:
        assert build_person(3, "Ana", "Example", "ana") == Person(
            id=3, display_name="Ana Example", initials="AE", color=AVATAR_PALETTE[3]
        )

    def test_initials_follow_the_username_fallback(self) -> None:
        assert build_person(1, "", "", "bruno").initials == "B"


@pytest.mark.unit
@pytest.mark.parametrize(("name", "short"), [("Ana Souza", "Ana"), ("person3", "person3")])
def test_first_name_is_the_first_word(name: str, short: str) -> None:
    assert first_name(name) == short

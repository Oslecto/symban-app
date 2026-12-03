import pytest

from apps.boards.domain.links import (
    BOARD_SLUG_MAX,
    CARD_SLUG_MAX,
    board_path,
    card_path,
    slugify_text,
)


@pytest.mark.unit
class TestSlugifyText:
    @pytest.mark.parametrize(
        ("text", "slug"),
        [
            ("Symban", "symban"),
            ("Segurança — Loja Web", "seguranca-loja-web"),
            ("  Já   foi!! ", "ja-foi"),
            ("K72.1 Título", "k72-1-titulo"),
            ("ßeta Ωmega", "eta-mega"),
            ("2026 — 42", "2026-42"),
            ("日本語", ""),
            ("—!?", ""),
            ("", ""),
        ],
    )
    def test_keeps_only_lowercase_ascii_letters_digits_and_single_dashes(
        self, text: str, slug: str
    ) -> None:
        assert slugify_text(text, 40) == slug

    def test_cuts_at_the_last_word_boundary_within_the_limit(self) -> None:
        assert slugify_text("alpha beta gamma", 12) == "alpha-beta"

    def test_a_cut_right_at_a_word_end_keeps_that_word(self) -> None:
        assert slugify_text("alpha beta gamma", 10) == "alpha-beta"

    def test_a_single_word_longer_than_the_limit_is_cut_hard(self) -> None:
        assert slugify_text("supercalifragilistic", 5) == "super"


@pytest.mark.unit
class TestBoardPath:
    def test_is_the_id_and_the_slug_of_the_name(self) -> None:
        assert board_path(1, "Symban") == "/b/1-symban/"

    def test_a_name_without_latin_letters_or_digits_is_the_bare_id(self) -> None:
        assert board_path(7, "日本語 —") == "/b/7/"

    def test_the_slug_is_at_most_board_slug_max(self) -> None:
        path = board_path(3, "word " * 30)
        slug = path.removeprefix("/b/3-").removesuffix("/")
        assert len(slug) <= BOARD_SLUG_MAX
        assert slug == "-".join(["word"] * 8)


@pytest.mark.unit
class TestCardPath:
    def test_is_the_board_path_then_the_task_id_key_and_title(self) -> None:
        path = card_path(1, "Symban", 1328, "K345", "URL amigável no board")
        assert path == "/b/1-symban/t/1328-k345-url-amigavel-no-board/"

    def test_a_subtask_key_keeps_its_number(self) -> None:
        assert card_path(1, "Symban", 9, "K72.1", "Fix") == "/b/1-symban/t/9-k72-1-fix/"

    def test_a_blank_board_name_and_title_still_name_the_card_key(self) -> None:
        assert card_path(2, "—", 5, "T3", "日本語") == "/b/2/t/5-t3/"

    def test_the_slug_is_at_most_card_slug_max(self) -> None:
        path = card_path(1, "Symban", 10, "K1", "long " * 40)
        slug = path.removeprefix("/b/1-symban/t/10-").removesuffix("/")
        assert len(slug) <= CARD_SLUG_MAX
        assert slug.startswith("k1-long-")
        assert not slug.endswith("-")

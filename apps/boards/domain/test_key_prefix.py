import pytest

from apps.boards.domain.exceptions import InvalidKeyPrefix
from apps.boards.domain.key_prefix import default_key_prefix, normalize_key_prefix


@pytest.mark.unit
class TestDefaultKeyPrefix:
    @pytest.mark.parametrize(
        ("name", "prefix"),
        [
            ("Kanban IA", "K"),
            ("Segurança — Loja Web", "S"),
            ("écrire", "E"),
            ("  2026 roadmap", "R"),
            ("ßeta", "S"),
            ("2026 — 42", "T"),
            ("日本語", "T"),
        ],
    )
    def test_is_the_first_latin_letter_of_the_name_in_upper_case(
        self, name: str, prefix: str
    ) -> None:
        assert default_key_prefix(name) == prefix


@pytest.mark.unit
class TestNormalizeKeyPrefix:
    @pytest.mark.parametrize(
        ("raw", "prefix"),
        [("K", "K"), (" sec ", "SEC"), ("ABCDE", "ABCDE"), ("", "S"), ("   ", "S")],
    )
    def test_upper_cases_the_given_prefix_or_falls_back_to_the_default(
        self, raw: str, prefix: str
    ) -> None:
        assert normalize_key_prefix(raw, "Segurança") == prefix

    @pytest.mark.parametrize("raw", ["ABCDEF", "K1", "K-", "É", "K K"])
    def test_rejects_anything_but_one_to_five_letters(self, raw: str) -> None:
        with pytest.raises(
            InvalidKeyPrefix, match=r"^Card key prefix must be 1 to 5 letters A.Z\.$"
        ):
            normalize_key_prefix(raw, "Kanban")

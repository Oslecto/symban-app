import pytest

from apps.agents.domain.text import has_control_or_invisible


@pytest.mark.unit
class TestHasControlOrInvisible:
    @pytest.mark.parametrize("char", ["\x00", "\x07", "\x1b", "\t", "​", "‮"])
    def test_finds_control_and_format_characters(self, char: str) -> None:
        assert has_control_or_invisible(f"Claude{char}coder") is True

    @pytest.mark.parametrize("text", ["", "Claude coder", "Zoë 2", "コーダー"])
    def test_accepts_visible_text(self, text: str) -> None:
        assert has_control_or_invisible(text) is False

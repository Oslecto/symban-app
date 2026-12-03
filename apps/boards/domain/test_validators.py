import pytest

from apps.boards.domain.exceptions import InvalidBoardName
from apps.boards.domain.validators import MAX_BOARD_NAME_LENGTH, normalize_board_name


@pytest.mark.unit
class TestNormalizeBoardName:
    def test_keeps_a_clean_name(self) -> None:
        assert normalize_board_name("Backlog") == "Backlog"

    def test_strips_and_collapses_whitespace(self) -> None:
        assert normalize_board_name("  Agent   work \n queue ") == "Agent work queue"

    @pytest.mark.parametrize("name", ["", "   ", "\n\t"])
    def test_rejects_blank_names(self, name: str) -> None:
        with pytest.raises(InvalidBoardName, match="required"):
            normalize_board_name(name)

    def test_accepts_a_name_at_the_limit(self) -> None:
        name = "x" * MAX_BOARD_NAME_LENGTH

        assert normalize_board_name(name) == name

    def test_rejects_a_name_over_the_limit(self) -> None:
        with pytest.raises(InvalidBoardName, match=str(MAX_BOARD_NAME_LENGTH)):
            normalize_board_name("x" * (MAX_BOARD_NAME_LENGTH + 1))

    def test_measures_the_limit_after_collapsing_whitespace(self) -> None:
        padded = "  " + "x" * MAX_BOARD_NAME_LENGTH + "  "

        assert normalize_board_name(padded) == "x" * MAX_BOARD_NAME_LENGTH

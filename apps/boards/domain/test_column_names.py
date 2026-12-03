import pytest

from apps.boards.domain.column_names import (
    ColumnChoice,
    ColumnName,
    column_name_key,
    match_column,
)
from apps.boards.domain.exceptions import ColumnNameAmbiguous, ColumnNameNotFound

Col = ColumnChoice

# Ids out of the screen order, like the real board 1.
BOARD = [
    Col(4, "Backlog", 0),
    Col(8, "Definição da Solução/Design", 2),
    Col(1, "A fazer", 1),
    Col(5, "Em revisão", 3),
]


@pytest.mark.unit
class TestColumnNameKey:
    @pytest.mark.parametrize(
        ("typed", "stored"),
        [
            ("definicao da solucao/design", "Definição da Solução/Design"),
            ("EM REVISÃO", "Em revisão"),
            ("  em   revisao ", "Em revisão"),
            ("Straße", "STRASSE"),
        ],
    )
    def test_ignores_case_accents_and_extra_spaces(self, typed: str, stored: str) -> None:
        assert column_name_key(typed) == column_name_key(stored)

    def test_is_the_folded_text(self) -> None:
        assert column_name_key(" Em  Revisão ") == "em revisao"

    def test_a_prefix_is_another_key(self) -> None:
        assert column_name_key("Definição") != column_name_key("Definição da Solução/Design")


@pytest.mark.unit
class TestMatchColumn:
    def test_finds_the_one_column_with_that_name(self) -> None:
        assert match_column(ColumnName("em revisao"), "Kanban IA", BOARD) == 5

    def test_a_prefix_does_not_match_and_the_error_lists_the_columns_in_screen_order(
        self,
    ) -> None:
        with pytest.raises(ColumnNameNotFound) as raised:
            match_column(ColumnName("Definição"), "Kanban IA", BOARD)

        assert str(raised.value) == (
            'Column "Definição" not found on board "Kanban IA". Columns: Backlog (4), '
            "A fazer (1), Definição da Solução/Design (8), Em revisão (5)."
        )

    def test_a_name_on_two_columns_is_ambiguous(self) -> None:
        board = [*BOARD, Col(12, "PRONTO", 5), Col(3, "Pronto", 4)]

        with pytest.raises(ColumnNameAmbiguous) as raised:
            match_column(ColumnName("pronto"), "Ops", board)

        assert str(raised.value) == (
            'Column name "pronto" matches 2 columns on board "Ops": Pronto (3), PRONTO (12). '
            "Use column_id."
        )

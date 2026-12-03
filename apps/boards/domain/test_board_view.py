import pytest

from apps.boards.domain.board_view import BoardView


@pytest.mark.unit
class TestBoardViewQuery:
    def test_the_default_view_has_no_query(self) -> None:
        assert BoardView().query() == ""

    def test_carries_subtasks_then_labels_then_fields(self) -> None:
        view = BoardView(
            hide_subtasks=True,
            label_ids=(3, 1),
            field_pairs=(("f.risk.in", "High"), ("f.pr", "set")),
        )

        assert view.query() == "?subtasks=hide&labels=3,1&f.risk.in=High&f.pr=set"

    def test_carries_the_search_after_the_labels(self) -> None:
        view = BoardView(label_ids=(3,), field_pairs=(("f.pr", "set"),), q="al 3&")

        assert view.query() == "?labels=3&q=al+3%26&f.pr=set"

    def test_encodes_field_values(self) -> None:
        view = BoardView(field_pairs=(("f.pr.has", "a b&c"),))

        assert view.query() == "?f.pr.has=a+b%26c"


@pytest.mark.unit
class TestBoardViewFieldQuery:
    def test_groups_the_field_pairs_by_name_in_the_order_sent(self) -> None:
        view = BoardView(field_pairs=(("f.risk.in", "Low"), ("f.pr", "set"), ("f.risk.in", "High")))

        assert view.field_query() == {"f.risk.in": ["Low", "High"], "f.pr": ["set"]}

    def test_is_empty_without_fields(self) -> None:
        assert BoardView(hide_subtasks=True, label_ids=(1,)).field_query() == {}

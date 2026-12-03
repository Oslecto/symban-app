import pytest

from apps.boards.usecases import list_board_templates


@pytest.mark.unit
class TestListBoardTemplates:
    def test_lists_every_template_with_its_columns(self) -> None:
        templates = list_board_templates.execute()

        assert [(t.key, len(t.columns)) for t in templates] == [
            ("prospecting", 5),
            ("dev", 5),
            ("marketing", 5),
            ("activities", 3),
            ("blank", 3),
            ("support", 5),
            ("accounts_payable", 5),
            ("recruiting", 5),
        ]

import pytest

from apps.boards.domain.exceptions import UnknownBoardTemplate
from apps.boards.domain.templates import BOARD_TEMPLATES, DEFAULT_TEMPLATE, board_template


@pytest.mark.unit
class TestBoardTemplates:
    def test_offers_the_new_board_modal_templates_then_the_k148_areas_in_order(self) -> None:
        assert [(t.key, t.name, t.columns) for t in BOARD_TEMPLATES] == [
            (
                "prospecting",
                "Prospecting",
                ("Lead", "Contacted", "Meeting", "Proposal", "Won/Lost"),
            ),
            ("dev", "Dev", ("Backlog", "In development", "In review", "QA", "Ready")),
            ("marketing", "Marketing", ("Idea", "Planning", "Production", "Live", "Review")),
            ("activities", "Activities", ("To do", "Doing", "Done")),
            ("blank", "Blank", ("To do", "In progress", "Done")),
            (
                "support",
                "Support",
                ("New", "Triage", "Answering", "Waiting on customer", "Solved"),
            ),
            (
                "accounts_payable",
                "Bills to pay",
                ("Received", "Check", "Approval", "Scheduled", "Paid"),
            ),
            (
                "recruiting",
                "Hiring",
                ("Opening", "Screening", "Interviews", "Offer", "Hired"),
            ),
        ]

    def test_the_default_keeps_the_columns_every_board_had_before_templates(self) -> None:
        assert board_template(DEFAULT_TEMPLATE).columns == ("To do", "Doing", "Done")

    def test_finds_a_template_by_key(self) -> None:
        assert board_template("dev").name == "Dev"

    @pytest.mark.parametrize("key", ["", "Dev", "kanban"])
    def test_rejects_an_unknown_key(self, key: str) -> None:
        with pytest.raises(UnknownBoardTemplate, match=r"^Unknown board template"):
            board_template(key)

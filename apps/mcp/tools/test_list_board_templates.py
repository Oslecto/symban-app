import pytest

from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools import list_board_templates


@pytest.mark.unit
class TestListBoardTemplates:
    def test_lists_each_template_with_its_columns(self) -> None:
        result = list_board_templates.TOOL.handler(FakeAgent(), {})

        assert result["templates"][0] == {
            "key": "prospecting",
            "name": "Prospecting",
            "columns": ["Lead", "Contacted", "Meeting", "Proposal", "Won/Lost"],
        }
        assert [t["key"] for t in result["templates"]] == [
            "prospecting",
            "dev",
            "marketing",
            "activities",
            "blank",
            "support",
            "accounts_payable",
            "recruiting",
        ]

import pytest

from apps.boards.domain.onboarding import ONBOARDING_GUIDE
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools import get_onboarding_guide
from apps.mcp.tools.base import ToolError


@pytest.mark.unit
class TestGetOnboardingGuide:
    def test_without_an_area_it_is_the_guide_and_the_areas(self) -> None:
        result = get_onboarding_guide.TOOL.handler(FakeAgent(), {})

        assert result["guide"] == ONBOARDING_GUIDE
        assert [area["key"] for area in result["areas"]] == [
            "sales",
            "support",
            "accounts_payable",
            "recruiting",
            "software",
            "generic",
        ]
        assert result["areas"][1] == {
            "key": "support",
            "name": "Customer support",
            "template": "support",
            "stages": ["New", "Triage", "Answering", "Waiting on customer", "Solved"],
        }
        assert result["area"] is None

    def test_with_an_area_it_has_the_stages_agents_playbook_and_roles(self) -> None:
        area = get_onboarding_guide.TOOL.handler(FakeAgent(), {"area": "sales"})["area"]

        assert area["key"] == "sales"
        assert area["template"] == "prospecting"
        assert area["board_name"] == "Sales"
        assert area["stages"][2] == {
            "name": "Meeting",
            "agent": None,
            "goal": "Understand the need in a conversation.",
            "exit_rule": "The meeting happened and its notes are on the card.",
        }
        assert area["approvals"] == ["before sending anything to a customer", "before any discount"]
        assert area["agents"] == [
            {"name": "Coordinator", "color": "slate"},
            {"name": "SDR", "color": "blue"},
            {"name": "Proposals", "color": "green"},
        ]
        assert area["playbook"].startswith("# Sales: stages and rules\n")
        assert [role["agent"] for role in area["roles"]] == ["Coordinator", "SDR", "Proposals"]
        assert area["roles"][1]["content"].startswith("# SDR\n")

    def test_an_unknown_area_is_a_tool_error(self) -> None:
        with pytest.raises(ToolError, match=r"^Unknown area 'finance'; use one of: sales, "):
            get_onboarding_guide.TOOL.handler(FakeAgent(), {"area": "finance"})

    def test_offers_the_six_areas_in_its_schema(self) -> None:
        area = get_onboarding_guide.TOOL.input_schema["properties"]["area"]

        assert area["enum"] == [
            "sales",
            "support",
            "accounts_payable",
            "recruiting",
            "software",
            "generic",
        ]

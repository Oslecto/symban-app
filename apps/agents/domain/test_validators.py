import pytest

from apps.agents.domain.entities import AgentColor
from apps.agents.domain.exceptions import InvalidAgentColor, InvalidAgentName
from apps.agents.domain.validators import (
    MAX_AGENT_NAME_LENGTH,
    normalize_agent_name,
    validate_agent_color,
)


@pytest.mark.unit
class TestNormalizeAgentName:
    def test_strips_and_collapses_whitespace(self) -> None:
        assert normalize_agent_name("  Claude   coder \n") == "Claude coder"

    @pytest.mark.parametrize("name", ["", "   ", "\n\t"])
    def test_rejects_blank_names(self, name: str) -> None:
        with pytest.raises(InvalidAgentName, match=r"^Agent name is required\.$"):
            normalize_agent_name(name)

    def test_accepts_a_name_at_the_limit(self) -> None:
        name = "x" * MAX_AGENT_NAME_LENGTH

        assert normalize_agent_name(name) == name

    def test_rejects_a_name_over_the_limit(self) -> None:
        with pytest.raises(InvalidAgentName, match="at most 40 characters"):
            normalize_agent_name("x" * (MAX_AGENT_NAME_LENGTH + 1))

    @pytest.mark.parametrize("char", ["\x00", "\x07", "\x1b", "\u200b", "\u202e"])
    def test_rejects_control_and_invisible_characters(self, char: str) -> None:
        # The MCP tool has no form in front of it: a NUL would reach Postgres,
        # which refuses it with a crash, not a message (K31.4).
        with pytest.raises(
            InvalidAgentName,
            match=r"^Agent name cannot contain control or invisible characters\.$",
        ):
            normalize_agent_name(f"Claude{char}coder")


@pytest.mark.unit
class TestValidateAgentColor:
    def test_the_palette_is_the_eight_design_keys(self) -> None:
        assert [color.value for color in AgentColor] == [
            "orange",
            "blue",
            "violet",
            "green",
            "indigo",
            "olive",
            "pink",
            "slate",
        ]

    @pytest.mark.parametrize("color", list(AgentColor))
    def test_accepts_every_palette_key(self, color: AgentColor) -> None:
        assert validate_agent_color(color.value) is color

    def test_ignores_case_and_surrounding_whitespace(self) -> None:
        assert validate_agent_color(" Indigo ") is AgentColor.INDIGO

    @pytest.mark.parametrize("color", ["", "#4338ca", "red", "teal", "indig"])
    def test_rejects_anything_outside_the_palette(self, color: str) -> None:
        with pytest.raises(InvalidAgentColor, match=r"^Pick one of the agent colors\.$"):
            validate_agent_color(color)

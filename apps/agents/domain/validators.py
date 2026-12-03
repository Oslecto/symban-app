from apps.agents.domain.entities import AgentColor
from apps.agents.domain.exceptions import InvalidAgentColor, InvalidAgentName
from apps.agents.domain.text import has_control_or_invisible

# Mirrors `Agent.name` (max_length=40): the name shows on cards and chips.
MAX_AGENT_NAME_LENGTH = 40


def normalize_agent_name(name: str) -> str:
    """Collapse internal whitespace and strip the ends.

    Raises InvalidAgentName when nothing is left, the result is too long,
    or it holds a control or invisible character.
    """
    normalized = " ".join(name.split())
    if not normalized:
        raise InvalidAgentName("Agent name is required.")
    if len(normalized) > MAX_AGENT_NAME_LENGTH:
        raise InvalidAgentName(f"Agent name must be at most {MAX_AGENT_NAME_LENGTH} characters.")
    if has_control_or_invisible(normalized):
        raise InvalidAgentName("Agent name cannot contain control or invisible characters.")
    return normalized


def validate_agent_color(color: str) -> AgentColor:
    """Accept only a palette key, compared ignoring case and surrounding spaces."""
    try:
        return AgentColor(color.strip().lower())
    except ValueError:
        raise InvalidAgentColor("Pick one of the agent colors.") from None

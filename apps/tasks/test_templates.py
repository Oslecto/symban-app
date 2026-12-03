import pytest
from django.template.loader import render_to_string

from apps.agents.domain.entities import AgentColor
from apps.tasks.domain.cards import TaskCard, agent_assignee
from apps.tasks.domain.statuses import AgentStatus
from core._style_helpers import raw_agent_color_styles


def _card(color: AgentColor) -> TaskCard:
    agent = agent_assignee(7, "SDR Agent", color.value, AgentStatus.WORKING)
    return TaskCard(id=3, column_id=1, title="Call Acme", assignees=(agent,))


@pytest.mark.integration
@pytest.mark.parametrize("color", list(AgentColor))
@pytest.mark.parametrize(
    ("template", "painted"),
    [
        # Card: the agent avatar square.
        ("tasks/_card.html", 1),
        # Assignee chip: tinted border + background, then its avatar.
        ("tasks/_assignees.html", 2),
    ],
)
def test_agent_color_is_painted_through_its_token(
    template: str, painted: int, color: AgentColor
) -> None:
    html = render_to_string(template, {"task": _card(color)})

    with_token, raw = raw_agent_color_styles(html, color.value)

    assert len(with_token) == painted
    assert raw == []


@pytest.mark.integration
@pytest.mark.parametrize("color", list(AgentColor))
def test_avatar_paints_the_agent_token(color: AgentColor) -> None:
    assignee = agent_assignee(7, "SDR Agent", color.value, AgentStatus.NONE)

    html = render_to_string(
        "tasks/_avatar.html",
        {"agent": True, "initials": assignee.initials, "color": assignee.color},
    )

    assert raw_agent_color_styles(html, color.value) == (
        [f"background-color: var(--agent-{color.value})"],
        [],
    )

"""How the agent tools (K109) send an agent and report its errors."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from apps.agents.domain.exceptions import AgentError, AgentNotFound
from apps.agents.domain.images import avatar_path
from apps.mcp.tools.base import JSONObject, ToolError

if TYPE_CHECKING:
    from apps.agents.models import Agent

UNKNOWN_AGENT = "agent_id {agent_id} is not an agent of your workspace (list_agents)."
AGENT_ID_PROPERTY: JSONObject = {
    "type": "integer",
    "minimum": 1,
    "description": "From list_agents (include_archived for archived ones).",
}


def agent_json(agent: "Agent") -> JSONObject:
    """Only what list_agents and whoami already show: never a token, a
    webhook URL, its Authorization value or its signing secret (ADR-001,
    Exceptions)."""
    return {
        "id": agent.id,
        "name": agent.name,
        "color": agent.color,
        "board": {"id": agent.board_id, "name": agent.board.name},
        # K109: when it was archived, None while active.
        "archived_at": None if agent.archived_at is None else agent.archived_at.isoformat(),
        "image_url": image_url(agent),
    }


def image_url(agent: "Agent") -> str | None:
    """K219: a path on this server, read with the same Bearer token as an
    attachment's url; None without an image (initials and color)."""
    return None if agent.image_id is None else avatar_path(agent.image_id)


@contextmanager
def agent_errors(agent_id: int) -> Iterator[None]:
    """The agent tools' domain errors as ToolError. An unknown agent and one
    of another workspace read alike, as for as_agent (apps/mcp/acting.py)."""
    try:
        yield
    except AgentNotFound as exc:
        raise ToolError(UNKNOWN_AGENT.format(agent_id=agent_id)) from exc
    except AgentError as exc:
        raise ToolError(str(exc)) from exc

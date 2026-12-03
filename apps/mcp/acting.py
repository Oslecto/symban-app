"""Who an MCP write acts as (K31.2).

A credential (an agent token or a workspace token) authorizes access to a
workspace; it no longer decides who acts. Every write names its agent in
`as_agent`, for both kinds of token (the owner, K31 #6: no default to an agent
token's owner). The declared agent is attribution and coordination, not
proof against impersonation: any credential of the workspace may name any
of its agents.

K65: the workspace writes (create_board, create_agent) take an optional
as_agent. Without it an agent token acts as its own agent and a workspace
token as no agent (protocol._acting_or_not).
"""

from typing import Any

from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.exceptions import AgentArchived, AgentNotFound
from apps.agents.usecases import check_reach, get_workspace_agent
from apps.analytics.usecases import record_agent_connected
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import AS_AGENT, JSONObject, ToolError

MISSING_AS_AGENT = (
    "as_agent is required on every write: the id of the agent of your workspace "
    "you act as (list_agents). Your token only grants access to the workspace."
)
INVALID_AS_AGENT = (
    "as_agent must be a positive integer: the id of an agent of your workspace (list_agents)."
)
UNKNOWN_AS_AGENT = "as_agent {agent_id} is not an agent of your workspace (list_agents)."


def _is_positive_integer(value: Any) -> bool:
    # bool is an int subclass in Python; JSON `true` is not an agent id.
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def as_agent_argument(arguments: JSONObject) -> int:
    """The agent id a write's arguments name. Checked before the tool's own
    schema so a missing as_agent gets this message, not a generic one."""
    value = arguments.get(AS_AGENT)
    if value is None:
        raise ToolError(MISSING_AS_AGENT)
    if not _is_positive_integer(value):
        raise ToolError(INVALID_AS_AGENT)
    agent_id: int = value
    return agent_id


def optional_as_agent_argument(arguments: JSONObject) -> int | None:
    """The agent id a workspace write names (K65), or None when it names
    none: as_agent left out or null. A given one is checked as in any write."""
    if arguments.get(AS_AGENT) is None:
        return None
    return as_agent_argument(arguments)


def acting_agent(auth: AuthContext, agent_id: int) -> AuthenticatedAgent:
    """The agent `agent_id` of the credential's workspace, on a board the
    credential reaches (K395.3: a member's connection never acts as a
    private board's agent). Unknown, foreign and out-of-reach ids get one
    message, so a caller cannot probe other workspaces or private boards.
    A resolved agent is one this call names: analytics records its
    connection (K209)."""
    try:
        # Reach first: an archived agent out of reach is unknown too, not
        # "archived", which would tell the id exists (K395.3 review).
        check_reach.agent(auth.viewer, agent_id)
        agent = get_workspace_agent.execute(auth.workspace_id, agent_id)
    except AgentNotFound as exc:
        raise ToolError(UNKNOWN_AS_AGENT.format(agent_id=agent_id)) from exc
    except AgentArchived as exc:
        raise ToolError(str(exc)) from exc
    record_agent_connected.execute(auth, agent.id)
    return agent


def without_as_agent(arguments: JSONObject) -> JSONObject:
    """What a write tool's handler gets: who acts is its first argument."""
    return {name: value for name, value in arguments.items() if name != AS_AGENT}

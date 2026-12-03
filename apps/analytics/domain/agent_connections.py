"""The agent_connected event (K209): the first MCP call that names an agent
(an agent token, a write's as_agent, whoami's agent_id). Pure: no Django,
no I/O."""

from dataclasses import dataclass
from datetime import datetime

from apps.agents.domain.actors import ActorKind
from apps.analytics.domain.events import AGENT_CONNECTED, AnalyticsEvent, PropertyValue


@dataclass(frozen=True)
class AgentConnection:
    """What the event says of an agent's first call. `person_id` is the
    person it counts under (the person behind the credential, else the
    workspace's owner: K261), None when there is none; `client_name` is the
    credential's label, which only an OAuth connection fills with its
    client's name. The names are read when the call happens (K261)."""

    workspace_id: int
    agent_id: int
    board_id: int
    oauth: bool
    person_id: int | None
    client_name: str
    first_in_workspace: bool
    workspace_name: str
    board_name: str
    agent_name: str


def agent_connected_event(connection: AgentConnection, time: datetime) -> AnalyticsEvent:
    """Counted under the person, so the funnel sign-up -> agent_connected
    closes per user on the free plan. Without one (a workspace with no
    owner left) the agent stands in as a device: never `user_id =
    agent_id`, which would collide with a person's id."""
    properties: dict[str, PropertyValue] = {
        "agent_id": connection.agent_id,
        "board_id": connection.board_id,
        "auth_kind": "oauth" if connection.oauth else "token",
        "is_first_agent_in_workspace": connection.first_in_workspace,
        # As card_written says it: the user_id may be a person's, the act is
        # the agent's.
        "actor_kind": ActorKind.AGENT.value,
        "workspace_name": connection.workspace_name,
        "board_name": connection.board_name,
        "agent_name": connection.agent_name,
    }
    # A static token's label is whatever a person typed: never sent.
    if connection.oauth and connection.client_name:
        properties["mcp_client"] = connection.client_name
    device_id = None if connection.person_id is not None else f"agent-{connection.agent_id}"
    return AnalyticsEvent(
        AGENT_CONNECTED,
        time=time,
        user_id=connection.person_id,
        device_id=device_id,
        workspace_id=connection.workspace_id,
        properties=properties,
    )

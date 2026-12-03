from dataclasses import dataclass
from typing import Protocol

from apps.agents.domain.credentials import AuthContext


class InWorkspace(Protocol):
    """What a read tool gets of the caller: the workspace, nothing else
    (K31.2). An AuthContext satisfies it, and so does an agent."""

    @property
    def workspace_id(self) -> int: ...


class AuthenticatedAgent(Protocol):
    """An agent of the request's workspace: the one a write acts as
    (`as_agent`, K31.2), or an agent token's own agent.

    A protocol, not a class: the `Agent` model from #7 satisfies it as is
    (`id`, `name`, `workspace_id`, `color`), and tests pass a plain dataclass. Tools
    read the workspace from here, never from an argument, so an agent cannot
    reach another workspace by asking for it.
    """

    @property
    def id(self) -> int: ...

    @property
    def name(self) -> str: ...

    @property
    def workspace_id(self) -> int: ...

    @property
    def color(self) -> str:
        """An AgentColor key (e.g. "indigo"), the same one the UI shows."""
        ...


@dataclass(frozen=True)
class McpSession:
    """One authenticated MCP request: the credential and, for an agent
    token, the agent it belongs to.

    A workspace token (K31.1) names no agent, so `agent` is None. Who a
    write acts as is not this agent but the call's `as_agent` (K31.2), for
    either credential; `agent` only serves whoami and list_deliveries.
    Built only by auth.open_session and test helpers.
    """

    auth: AuthContext
    agent: AuthenticatedAgent | None = None

    def __post_init__(self) -> None:
        agent_id = None if self.agent is None else self.agent.id
        if agent_id != self.auth.agent_id:
            raise ValueError("The session's agent must be the one its credential names.")

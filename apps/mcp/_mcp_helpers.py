from dataclasses import dataclass
from datetime import datetime

from apps.agents.domain.credentials import AuthContext
from apps.mcp.agent import AuthenticatedAgent, McpSession


@dataclass(frozen=True)
class FakeAgent:
    """Stands in for the `Agent` model (#7) in MCP tests: it has the
    attributes of AuthenticatedAgent and nothing else."""

    id: int = 7
    name: str = "Coder"
    workspace_id: int = 3
    color: str = "orange"


@dataclass(frozen=True)
class FakeTask:
    """Stands in for the `Task` model (#8) in tests of tools whose use case
    is not on this branch yet."""

    id: int
    title: str
    column_id: int
    position: int | None
    description: str = ""
    archived_at: datetime | None = None
    parent_id: int | None = None
    key: str = ""


@dataclass(frozen=True)
class FakeKeyedTask:
    """What the approval tools read of a request's task: its key (K203.2)."""

    key: str


class FakeDomainError(Exception):
    """Stands in for a use case's domain exception (e.g. TaskNotFound)."""


@dataclass(frozen=True)
class FakeApproval:
    """Stands in for the `ApprovalRequest` model (#22) in unit tests. Its
    task is K<task_id>, the way the board keys a card."""

    id: int
    task_id: int
    agent_id: int
    question: str
    action_label: str = "Approve"
    state: str = "open"
    answer: str = ""
    answered_by_person_id: int | None = None
    answered_by_agent_id: int | None = None
    options: tuple[str, ...] = ()
    multiple: bool = False
    choices: tuple[str, ...] = ()

    @property
    def task(self) -> "FakeKeyedTask":
        return FakeKeyedTask(key=f"K{self.task_id}")


def agent_session(agent: AuthenticatedAgent | None = None, token_id: int = 1) -> McpSession:
    """An MCP request authenticated by an agent token (the legacy path)."""
    agent = agent or FakeAgent()
    auth = AuthContext.for_agent_token(agent.workspace_id, token_id, agent.id)
    return McpSession(auth, agent)


def workspace_session(workspace_id: int = 3, token_id: int = 5) -> McpSession:
    """An MCP request authenticated by a workspace token: no agent."""
    return McpSession(AuthContext.for_workspace_token(workspace_id, token_id))

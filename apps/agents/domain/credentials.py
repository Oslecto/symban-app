"""Who authenticated an MCP request, kept apart from who acts (K31).

A *credential* is what a request presents (an agent token or a workspace
token); an *actor* is who a change is attributed to. Until K31 they were
the same thing: an agent token both authenticated and named the agent.
A workspace token, or an OAuth connection (K107), authenticates a workspace
and names no agent; one MCP
connection (an AI assistant) can then serve several agents. Acting as one
of them is chosen per call (`as_agent`, K31.2), never by the credential.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal

from apps.agents.domain.actors import Actor, ActorKind
from apps.agents.domain.exceptions import CredentialsNeedAPerson, InvalidTokenLabel
from apps.agents.domain.text import has_control_or_invisible
from apps.boards.domain.access import Viewer

MAX_TOKEN_LABEL_LENGTH = 40
# Written into a task activity's payload when the change came through MCP.
MCP_SOURCE = "mcp"


class CredentialKind(StrEnum):
    AGENT_TOKEN = "agent_token"
    WORKSPACE_TOKEN = "workspace_token"
    OAUTH = "oauth"


@dataclass(frozen=True)
class AuthContext:
    """An authenticated MCP request: its workspace and the credential used.

    `agent_id` is the agent an agent token belongs to (the legacy path:
    the token is the agent). A workspace token has none. Build it with the
    two constructors; the invariant is checked either way.

    `person_id` (K209) is the person behind a workspace credential: who
    issued the static token or approved the OAuth connection, read off the
    row authentication already loads. None for an agent token (the token is
    the agent) and for a credential whose person was deleted.
    """

    workspace_id: int
    credential_kind: CredentialKind
    credential_id: int
    agent_id: int | None = None
    person_id: int | None = None

    def __post_init__(self) -> None:
        is_agent_token = self.credential_kind is CredentialKind.AGENT_TOKEN
        if is_agent_token and self.agent_id is None:
            raise ValueError("An agent token always names its agent.")
        if not is_agent_token and self.agent_id is not None:
            raise ValueError("A workspace token names no agent.")
        if is_agent_token and self.person_id is not None:
            raise ValueError("An agent token names no person.")

    @classmethod
    def for_agent_token(cls, workspace_id: int, token_id: int, agent_id: int) -> "AuthContext":
        return cls(workspace_id, CredentialKind.AGENT_TOKEN, token_id, agent_id)

    @classmethod
    def for_workspace_token(
        cls, workspace_id: int, token_id: int, *, person_id: int | None = None
    ) -> "AuthContext":
        return cls(workspace_id, CredentialKind.WORKSPACE_TOKEN, token_id, person_id=person_id)

    @classmethod
    def for_oauth(
        cls, workspace_id: int, connection_id: int, *, person_id: int | None = None
    ) -> "AuthContext":
        """An OAuth access token (K107): scope workspace, like a workspace
        token. The credential is the connection (the WorkspaceToken row of
        kind "oauth"), not the access token: it outlives every refresh, so
        it keys events and names the credential on the timeline."""
        return cls(workspace_id, CredentialKind.OAUTH, connection_id, person_id=person_id)

    @property
    def viewer(self) -> Viewer:
        """Who the credential reads and writes as (K395): its person, or
        for an agent token its agent."""
        return Viewer(self.workspace_id, self.person_id, self.agent_id)

    @property
    def scope(self) -> Literal["agent", "workspace"]:
        """What the credential reaches: one agent, or the whole workspace."""
        return "agent" if self.credential_kind is CredentialKind.AGENT_TOKEN else "workspace"


@dataclass(frozen=True)
class NewWorkspaceToken:
    """A workspace token just issued or rotated: its row id and the raw
    token, shown to the person once and never stored."""

    id: int
    raw: str


def credential_provenance(auth: AuthContext | None, actor: Actor | None) -> dict[str, Any]:
    """The keys a task activity gets when written during an MCP call.

    `{"source": "mcp", "credential": {"kind": ..., "id": ...}}`: which
    credential row was used, never the token, its prefix or its hash. The
    effective actor is the entry's own actor. Only entries an agent wrote
    carry it: the system (a job run inline) and people never act through
    a token. Outside an MCP call (`auth` None) there is nothing to add.
    """
    if auth is None or actor is None or not actor.is_agent:
        return {}
    credential = {"kind": auth.credential_kind.value, "id": auth.credential_id}
    return {"source": MCP_SOURCE, "credential": credential}


def status_via_credential(auth: AuthContext | None, actor: Actor | None) -> int | None:
    """The workspace credential (a workspace token or an OAuth connection,
    both WorkspaceToken rows) an agent's status change came through (K240),
    so the board can say whose connection runs the agent. An agent token is
    the agent itself, and the system or a person act through no connection:
    None for them, as outside an MCP call."""
    if auth is None or actor is None or not actor.is_agent or auth.scope != "workspace":
        return None
    return auth.credential_id


def change_credential(auth: AuthContext | None, actor: Actor | None) -> dict[str, Any] | None:
    """The credential a workspace webhook change names when it has no actor
    (K65): a workspace token's create_board/create_agent without as_agent.
    `{"kind": ..., "id": ...}`, never the token, as in credential_provenance.
    With an actor, the actor says who did it; outside an MCP call, None."""
    if auth is None or actor is not None:
        return None
    return {"kind": auth.credential_kind.value, "id": auth.credential_id}


def normalize_token_label(raw: str) -> str:
    """The label a person gives a workspace token, to tell connections apart
    ("Claude desktop"). Optional: blank is fine."""
    label = raw.strip()
    if len(label) > MAX_TOKEN_LABEL_LENGTH:
        raise InvalidTokenLabel(f"Label must be at most {MAX_TOKEN_LABEL_LENGTH} characters.")
    if has_control_or_invisible(label):
        raise InvalidTokenLabel("Label cannot contain control or invisible characters.")
    return label


def require_person(actor: Actor) -> int:
    """The person id of who manages a credential; an agent or an
    integration never may."""
    if actor.kind is not ActorKind.PERSON:
        raise CredentialsNeedAPerson()
    return actor.id

from dataclasses import dataclass

from apps.agents.domain.credentials import AuthContext, CredentialKind
from apps.agents.domain.exceptions import InvalidEventId

# Mirrors `ProcessedEvent.event_id` (max_length=100): room for a UUID or a
# ULID with a prefix, which is what agents are told to send.
MAX_EVENT_ID_LENGTH = 100


@dataclass(frozen=True)
class AgentEvent:
    """One state-changing MCP call, keyed by the agent and the event_id it
    sent. Replaying the same key must not repeat the effect (CLAUDE.md,
    "Idempotency"). Build it with `agent_event`, which validates the id.
    """

    agent_id: int
    event_id: str


@dataclass(frozen=True)
class WorkspaceTokenEvent:
    """A state-changing MCP call made with no agent to key it by (K65): a
    workspace token's create_board or create_agent without `as_agent`. Keyed
    by the token, so two connections sending the same event_id stay apart.
    Build it with `workspace_token_event`.
    """

    workspace_token_id: int
    event_id: str


# Who a processed event belongs to: exactly one owner, by construction.
KeyedEvent = AgentEvent | WorkspaceTokenEvent


def agent_event(agent_id: int, event_id: str) -> AgentEvent:
    """Raises InvalidEventId for a blank or oversized id. Not normalized
    beyond stripping: the agent's id is compared exactly.
    """
    return AgentEvent(agent_id=agent_id, event_id=_normalize_event_id(event_id))


def workspace_token_event(workspace_token_id: int, event_id: str) -> WorkspaceTokenEvent:
    """As agent_event, keyed by the workspace token instead."""
    return WorkspaceTokenEvent(
        workspace_token_id=workspace_token_id, event_id=_normalize_event_id(event_id)
    )


def keyed_event(agent_id: int | None, auth: AuthContext, event_id: str) -> KeyedEvent:
    """The key of a create_board/create_agent call (K65): the acting agent
    when there is one, else the workspace token that called without
    `as_agent`. An agent token always has its agent (the protocol defaults
    it to the token's own). Raises InvalidEventId as agent_event does."""
    if agent_id is not None:
        return agent_event(agent_id, event_id)
    if auth.credential_kind is CredentialKind.AGENT_TOKEN:
        raise ValueError("An agent token always acts as an agent.")
    return workspace_token_event(auth.credential_id, event_id)


def _normalize_event_id(event_id: str) -> str:
    stripped = event_id.strip()
    if not stripped:
        raise InvalidEventId("event_id is required.")
    if len(stripped) > MAX_EVENT_ID_LENGTH:
        raise InvalidEventId(f"event_id must be at most {MAX_EVENT_ID_LENGTH} characters.")
    return stripped

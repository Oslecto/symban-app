from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from apps.agents.domain.credentials import AuthContext
from apps.mcp.agent import AuthenticatedAgent, InWorkspace, McpSession

# Any: JSON values are arbitrary (str, int, bool, None, list, dict); the
# protocol layer only builds and serializes them.
JSONObject = dict[str, Any]

ReadHandler = Callable[[InWorkspace, JSONObject], JSONObject]
WriteHandler = Callable[[AuthenticatedAgent, JSONObject], JSONObject]
CredentialWriteHandler = Callable[[AuthenticatedAgent, AuthContext, JSONObject], JSONObject]
WorkspaceWriteHandler = Callable[[AuthenticatedAgent | None, AuthContext, JSONObject], JSONObject]
SessionHandler = Callable[[McpSession, JSONObject], JSONObject]

# K31.2: the argument every write carries, naming the agent it acts as. The
# credential only decides the workspace. K175: the full rule is said once,
# in the server instructions (protocol.INSTRUCTIONS), not in every tool.
AS_AGENT = "as_agent"
AS_AGENT_PROPERTY: JSONObject = {
    "type": "integer",
    "minimum": 1,
    "description": "Agent you act as.",
}

# K65: in the workspace writes (create_board, create_agent) as_agent may be
# left out; see WorkspaceWriteTool for who acts then.
OPTIONAL_AS_AGENT_PROPERTY: JSONObject = {
    "type": "integer",
    "minimum": 1,
    "description": "Agent you act as; optional here.",
}

# The idempotency key of a write (CLAUDE.md, "Idempotency"); the retry rule
# is in the server instructions too.
EVENT_ID_PROPERTY: JSONObject = {
    "type": "string",
    "minLength": 1,
    "description": "Unique per action.",
}


class ToolError(Exception):
    """A domain error the agent should not retry: invalid input or a broken
    business rule. The message goes back to the agent as is.

    Tools translate their use case's domain exceptions into this one, as a
    view turns them into a flash message. Failures on our side (database
    down) are not ToolErrors: they propagate and become an HTTP 500, which
    the agent may retry.
    """


def with_as_agent(schema: JSONObject) -> JSONObject:
    """A write tool's input schema: `schema` plus the required `as_agent`."""
    return {
        **schema,
        "properties": {**schema.get("properties", {}), AS_AGENT: AS_AGENT_PROPERTY},
        "required": [*schema.get("required", []), AS_AGENT],
    }


def with_optional_as_agent(schema: JSONObject) -> JSONObject:
    """A workspace write's input schema: `schema` plus an optional `as_agent`."""
    return {
        **schema,
        "properties": {**schema.get("properties", {}), AS_AGENT: OPTIONAL_AS_AGENT_PROPERTY},
    }


@dataclass(frozen=True)
class Tool:
    """What tools/list shows of one MCP tool. A registered tool is one of
    the kinds below; the kind decides what its handler gets, and the
    handler gets arguments already checked against `input_schema`."""

    name: str
    description: str
    input_schema: JSONObject


@dataclass(frozen=True)
class ReadTool(Tool):
    """Reads the workspace, for any credential. Identity-free: the handler
    gets only the workspace, so it cannot depend on who asks."""

    handler: ReadHandler


@dataclass(frozen=True)
class WriteTool(Tool):
    """Changes state, as the agent the call's `as_agent` names (K31.2).

    The handler gets that agent, already resolved in the credential's
    workspace, and the arguments without `as_agent`. Every write requires
    it, whatever the credential: it is who the change is attributed to and
    what event_id retries are keyed by.
    """

    handler: WriteHandler

    def __post_init__(self) -> None:
        _require_as_agent(self)


@dataclass(frozen=True)
class CredentialWriteTool(Tool):
    """A write tool (as above) whose handler also gets the credential: the
    playbook writes (K57.2), whose board defaults to the board of an agent
    token's own agent, as get_playbook's does. Who acts is still `as_agent`.
    """

    handler: CredentialWriteHandler

    def __post_init__(self) -> None:
        _require_as_agent(self)


@dataclass(frozen=True)
class WorkspaceWriteTool(Tool):
    """A write of the workspace itself, not of a board: create_board and
    create_agent (K65). `as_agent` is optional. Given, it is checked as in
    any write. Left out (or null), an agent token acts as its own agent and
    a workspace token as no agent: the handler then gets None, and keys the
    event_id by the credential it also gets.
    """

    handler: WorkspaceWriteHandler

    def __post_init__(self) -> None:
        properties = self.input_schema.get("properties", {})
        required = self.input_schema.get("required", [])
        if properties.get(AS_AGENT) != OPTIONAL_AS_AGENT_PROPERTY or AS_AGENT in required:
            raise ValueError(
                f"Workspace write tool {self.name!r} must take an optional as_agent "
                "(with_optional_as_agent)."
            )


def _require_as_agent(tool: Tool) -> None:
    properties = tool.input_schema.get("properties", {})
    required = tool.input_schema.get("required", [])
    if properties.get(AS_AGENT) != AS_AGENT_PROPERTY or AS_AGENT not in required:
        raise ValueError(f"Write tool {tool.name!r} must require as_agent (with_as_agent).")


@dataclass(frozen=True)
class SessionTool(Tool):
    """Reads the session itself (the credential, and an agent token's own
    agent): whoami, list_deliveries, the playbook reads (K57.2), whose
    board defaults to the token's agent's, and the lists that narrow to
    the boards the credential reaches (K395.2: list_boards, list_agents,
    list_integrations, list_waiting)."""

    handler: SessionHandler


AnyTool = ReadTool | WriteTool | CredentialWriteTool | WorkspaceWriteTool | SessionTool
# The kinds that change state: they take as_agent, required in all of them
# but WorkspaceWriteTool (K65).
WRITE_TOOLS = (WriteTool, CredentialWriteTool, WorkspaceWriteTool)

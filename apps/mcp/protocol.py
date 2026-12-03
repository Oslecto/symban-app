"""MCP over JSON-RPC 2.0, transport-agnostic.

The view hands each decoded HTTP body to `handle_message` and sends back
what it returns. Only the server side of the tools and prompts capabilities
is implemented: `initialize`, `ping`, `tools/list`, `tools/call`,
`prompts/list` and `prompts/get` (K148.3). The server is stateless, so
`initialize` creates no session.
"""

import json
from collections.abc import Callable, Mapping
from typing import Any

from apps.agents.domain.exceptions import ActingAgentOnAnotherBoard, EventIdUsedByAnotherAction
from apps.boards.domain.exceptions import BoardArchived
from apps.mcp import acting, reach
from apps.mcp.agent import AuthenticatedAgent, McpSession
from apps.mcp.prompts import PROMPTS, InvalidPromptArgument
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools.base import (
    AnyTool,
    CredentialWriteTool,
    JSONObject,
    ReadTool,
    SessionTool,
    ToolError,
    WorkspaceWriteTool,
    WriteTool,
)

# Newest first. A client asking for an unknown version gets the newest one
# and decides whether it can speak it (MCP lifecycle, version negotiation).
SUPPORTED_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]

SERVER_INFO = {"name": "Symban", "version": "0.1.0"}
# K175: the rules every write shares (as_agent, event_id, errors) are said
# here once, not in each tool's schema: tools/list stays within its budget
# (apps/mcp/test_tool_budget.py).
INSTRUCTIONS = (
    "Symban coordinates tasks between people and AI agents. Your token (an agent "
    "token or a workspace token) grants access to one workspace; it does not decide "
    "who acts. Every write (any tool that changes something) requires as_agent: the id "
    "of the agent of that workspace you act as (list_agents). The change is attributed "
    "to that agent, and 'you' in a tool's description means it. A write on a board (its "
    "tasks, columns, approvals, playbook or agents' roles) needs an agent of that board. "
    "Except create_board and create_agent: as_agent optional (without it an agent token "
    "acts as its own agent, a workspace token as no agent), and an agent of any board will "
    "do. Reads (whoami, get_*, list_*) take no as_agent. Start with get_board_summary; "
    "get_board and list_tasks only when you need the cards. A write with event_id is replay-safe: use a new event_id per "
    "action; a retry with the same as_agent and event_id returns the first result and "
    "changes nothing again, and a call that failed does not use it up. A tool error "
    "(isError) is invalid input or a broken rule: fix the call, do not retry it as is. An "
    "HTTP 5xx is a failure on our side: retry with the same event_id. "
    "set_agent_status sets the status of as_agent itself. request_approval asks as as_agent; "
    "approve and reply answer as as_agent, never as a person: an agent's answer is "
    "coordination, not proof that a human approved. create_agent creates an agent "
    "with no token and no webhook; MCP tokens and webhooks are managed by people in "
    "the UI only. Before your first write, read your board's playbook (get_playbook) "
    "and your role (whoami with agent_id). whoami returns playbook.version: re-read "
    "when it changes. When the workspace has no board, or someone asks to set up or "
    "organize a process, call get_onboarding_guide first and follow it."
)

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602


class _ProtocolError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _error(request_id: Any, code: int, message: str) -> JSONObject:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _initialize(
    params: JSONObject, session: McpSession, tools: Mapping[str, AnyTool]
) -> JSONObject:
    requested = params.get("protocolVersion")
    version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else LATEST_PROTOCOL_VERSION
    return {
        "protocolVersion": version,
        "capabilities": {"tools": {"listChanged": False}, "prompts": {"listChanged": False}},
        "serverInfo": SERVER_INFO,
        "instructions": INSTRUCTIONS,
    }


def _ping(params: JSONObject, session: McpSession, tools: Mapping[str, AnyTool]) -> JSONObject:
    return {}


def _list_tools(
    params: JSONObject, session: McpSession, tools: Mapping[str, AnyTool]
) -> JSONObject:
    return {
        "tools": [
            {"name": tool.name, "description": tool.description, "inputSchema": tool.input_schema}
            for tool in tools.values()
        ]
    }


def _tool_error(message: str) -> JSONObject:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _call_tool(params: JSONObject, session: McpSession, tools: Mapping[str, AnyTool]) -> JSONObject:
    name = params.get("name")
    arguments = params.get("arguments", {})
    if not isinstance(name, str) or not isinstance(arguments, dict):
        raise _ProtocolError(INVALID_PARAMS, "tools/call needs a 'name' and object 'arguments'.")
    if name not in tools:
        raise _ProtocolError(INVALID_PARAMS, f"Unknown tool: {name}")
    tool = tools[name]
    # Input and domain errors are tool results, not protocol errors, so the
    # agent reads the message and corrects itself instead of retrying. The
    # board check of as_agent (K57.4) and the archived-board refusal (K157.4)
    # run in every board write's use case, and so does the event_id claim
    # (K431: an id spent on another action): translated here once, not in
    # each of those tools.
    try:
        output = _run(tool, session, arguments)
    except (
        InvalidArguments,
        ToolError,
        ActingAgentOnAnotherBoard,
        BoardArchived,
        EventIdUsedByAnotherAction,
    ) as exc:
        return _tool_error(str(exc))
    return {
        "content": [{"type": "text", "text": json.dumps(output)}],
        "structuredContent": output,
        "isError": False,
    }


def _run(tool: AnyTool, session: McpSession, arguments: JSONObject) -> JSONObject:
    match tool:
        case SessionTool():
            return tool.handler(session, _reachable(tool, session, arguments))
        case ReadTool():
            return tool.handler(session.auth, _reachable(tool, session, arguments))
        case WriteTool():
            agent, validated = _acting(tool, session, arguments)
            return tool.handler(agent, validated)
        case CredentialWriteTool():
            agent, validated = _acting(tool, session, arguments)
            return tool.handler(agent, session.auth, validated)
        case WorkspaceWriteTool():
            maybe_agent, validated = _acting_or_not(tool, session, arguments)
            return tool.handler(maybe_agent, session.auth, validated)


def _reachable(tool: AnyTool, session: McpSession, arguments: JSONObject) -> JSONObject:
    """A call's arguments, checked against the schema and then against the
    boards the credential reaches (K395.2 reads, K395.3 writes)."""
    validated = validate_arguments(tool.input_schema, arguments)
    reach.check_arguments(session.auth, validated)
    return validated


def _acting(
    tool: WriteTool | CredentialWriteTool, session: McpSession, arguments: JSONObject
) -> tuple[AuthenticatedAgent, JSONObject]:
    """A write's agent and its arguments without as_agent. as_agent before
    the schema, so a write without it gets the message that explains it
    rather than a generic "required". The agent is resolved in the
    credential's workspace for either kind of token (K31.2), never
    defaulted to an agent token's own agent."""
    agent_id = acting.as_agent_argument(arguments)
    validated = _reachable(tool, session, arguments)
    agent = acting.acting_agent(session.auth, agent_id)
    return agent, acting.without_as_agent(validated)


def _acting_or_not(
    tool: WorkspaceWriteTool, session: McpSession, arguments: JSONObject
) -> tuple[AuthenticatedAgent | None, JSONObject]:
    """A workspace write's agent (K65): `as_agent` when given, checked as in
    _acting; else an agent token's own agent (the owner, approval #39: it has a
    real owner), else None for a workspace token. A null as_agent counts as
    left out, so it is dropped before the schema, which wants an integer."""
    agent_id = acting.optional_as_agent_argument(arguments)
    validated = _reachable(tool, session, acting.without_as_agent(arguments))
    agent_id = agent_id if agent_id is not None else session.auth.agent_id
    if agent_id is None:
        return None, validated
    return acting.acting_agent(session.auth, agent_id), validated


def _list_prompts(
    params: JSONObject, session: McpSession, tools: Mapping[str, AnyTool]
) -> JSONObject:
    return {
        "prompts": [
            {
                "name": prompt.name,
                "title": prompt.title,
                "description": prompt.description,
                "arguments": [
                    {"name": arg.name, "description": arg.description, "required": False}
                    for arg in prompt.arguments
                ],
            }
            for prompt in PROMPTS.values()
        ]
    }


def _prompt_arguments(name: str, arguments: JSONObject) -> dict[str, str]:
    """A prompt's arguments, checked against what it declares. Unlike a
    tool's input, a bad prompt argument is a protocol error (MCP spec,
    prompts: -32602), since no tool result exists to carry it."""
    declared = {arg.name for arg in PROMPTS[name].arguments}
    for key, value in arguments.items():
        if key not in declared:
            raise _ProtocolError(INVALID_PARAMS, f"Unknown argument for {name}: {key}")
        if not isinstance(value, str):
            raise _ProtocolError(INVALID_PARAMS, f"Prompt arguments are strings: {key}")
    return dict(arguments)


def _get_prompt(
    params: JSONObject, session: McpSession, tools: Mapping[str, AnyTool]
) -> JSONObject:
    name = params.get("name")
    arguments = params.get("arguments", {})
    if not isinstance(name, str) or not isinstance(arguments, dict):
        raise _ProtocolError(INVALID_PARAMS, "prompts/get needs a 'name' and object 'arguments'.")
    if name not in PROMPTS:
        raise _ProtocolError(INVALID_PARAMS, f"Unknown prompt: {name}")
    prompt = PROMPTS[name]
    try:
        text = prompt.render(_prompt_arguments(name, arguments))
    except InvalidPromptArgument as exc:
        raise _ProtocolError(INVALID_PARAMS, str(exc)) from exc
    return {
        "description": prompt.summary,
        "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
    }


_Method = Callable[[JSONObject, McpSession, Mapping[str, AnyTool]], JSONObject]

METHODS: dict[str, _Method] = {
    "initialize": _initialize,
    "ping": _ping,
    "tools/list": _list_tools,
    "tools/call": _call_tool,
    "prompts/list": _list_prompts,
    "prompts/get": _get_prompt,
}


def _is_valid_request(message: JSONObject) -> bool:
    return (
        message.get("jsonrpc") == "2.0"
        and isinstance(message.get("method"), str)
        and isinstance(message.get("params", {}), dict)
    )


def handle_message(
    message: object, session: McpSession, tools: Mapping[str, AnyTool]
) -> JSONObject | None:
    """Answer one JSON-RPC message. None means there is nothing to answer:
    a notification, or a response the client sent us."""
    if not isinstance(message, dict):
        return _error(None, INVALID_REQUEST, "Invalid Request")
    request_id = message.get("id")
    if "method" not in message and ("result" in message or "error" in message):
        return None
    if not _is_valid_request(message):
        return _error(request_id, INVALID_REQUEST, "Invalid Request")
    if "id" not in message:
        return None
    method = METHODS.get(message["method"])
    if method is None:
        return _error(request_id, METHOD_NOT_FOUND, f"Method not found: {message['method']}")
    try:
        result = method(message.get("params", {}), session, tools)
    except _ProtocolError as exc:
        return _error(request_id, exc.code, exc.message)
    return {"jsonrpc": "2.0", "id": request_id, "result": result}

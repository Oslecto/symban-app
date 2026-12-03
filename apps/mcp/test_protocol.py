import json

import pytest

from apps.agents.factories import AgentFactory
from apps.mcp._mcp_helpers import agent_session, workspace_session
from apps.mcp.acting import INVALID_AS_AGENT, MISSING_AS_AGENT, UNKNOWN_AS_AGENT
from apps.mcp.agent import AuthenticatedAgent, InWorkspace, McpSession
from apps.mcp.protocol import (
    INVALID_PARAMS,
    INVALID_REQUEST,
    LATEST_PROTOCOL_VERSION,
    METHOD_NOT_FOUND,
    handle_message,
)
from apps.mcp.tools.base import (
    AS_AGENT_PROPERTY,
    JSONObject,
    ReadTool,
    SessionTool,
    ToolError,
    WriteTool,
    with_as_agent,
)


def _echo(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    return {"workspace_id": scope.workspace_id, "text": arguments["text"]}


def _refuse(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    raise ToolError("Board name is required.")


ECHO = ReadTool(
    name="echo",
    description="Echo the text back.",
    input_schema={
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
        "additionalProperties": False,
    },
    handler=_echo,
)
REFUSE = ReadTool(
    name="refuse",
    description="Always fails with a domain error.",
    input_schema={"type": "object", "additionalProperties": False},
    handler=_refuse,
)


def _describe(session: McpSession, arguments: JSONObject) -> JSONObject:
    return {"workspace_id": session.auth.workspace_id, "scope": session.auth.scope}


# A tool that reads the session itself, as whoami does.
DESCRIBE = SessionTool(
    name="describe",
    description="The credential of the call.",
    input_schema={"type": "object", "additionalProperties": False},
    handler=_describe,
)

SIGNED: list[tuple[int, JSONObject]] = []


def _sign(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    SIGNED.append((agent.id, arguments))
    return {"agent": agent.id, "name": agent.name, "arguments": arguments}


# A write: it acts as the agent `as_agent` names.
SIGN = WriteTool(
    name="sign",
    description="Sign the text as an agent.",
    input_schema=with_as_agent(
        {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
            "additionalProperties": False,
        }
    ),
    handler=_sign,
)
TOOLS = {tool.name: tool for tool in (ECHO, REFUSE, DESCRIBE, SIGN)}


def _call(
    method: str,
    params: JSONObject | None = None,
    request_id: int = 1,
    session: McpSession | None = None,
) -> JSONObject:
    message: JSONObject = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    response = handle_message(message, session or agent_session(), TOOLS)
    assert response is not None
    return response


@pytest.mark.unit
class TestInitialize:
    def test_echoes_a_supported_protocol_version(self) -> None:
        response = _call("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}})

        assert response["jsonrpc"] == "2.0"
        assert response["id"] == 1
        assert response["result"]["protocolVersion"] == "2025-03-26"

    def test_answers_with_the_latest_version_for_an_unknown_one(self) -> None:
        response = _call("initialize", {"protocolVersion": "1999-01-01", "capabilities": {}})

        assert response["result"]["protocolVersion"] == LATEST_PROTOCOL_VERSION

    def test_announces_tools_prompts_and_the_server(self) -> None:
        result = _call("initialize", {"protocolVersion": LATEST_PROTOCOL_VERSION})["result"]

        assert result["capabilities"] == {
            "tools": {"listChanged": False},
            "prompts": {"listChanged": False},
        }
        assert result["serverInfo"]["name"] == "Symban"

    def test_the_instructions_name_get_board_summary_as_the_first_read(self) -> None:
        # K203.5: the cheap read first; the cards only when needed.
        result = _call("initialize", {"protocolVersion": LATEST_PROTOCOL_VERSION})["result"]

        assert (
            "Start with get_board_summary; get_board and list_tasks only when you need the cards."
        ) in result["instructions"]

    def test_the_instructions_point_a_new_setup_to_the_onboarding_guide(self) -> None:
        result = _call("initialize", {"protocolVersion": LATEST_PROTOCOL_VERSION})["result"]

        assert result["instructions"].endswith(
            " When the workspace has no board, or someone asks to set up or organize a "
            "process, call get_onboarding_guide first and follow it."
        )


@pytest.mark.unit
class TestPing:
    def test_answers_with_an_empty_result(self) -> None:
        assert _call("ping", request_id=9) == {"jsonrpc": "2.0", "id": 9, "result": {}}


@pytest.mark.unit
class TestToolsList:
    def test_lists_every_tool_with_its_schema(self) -> None:
        result = _call("tools/list")["result"]

        assert result == {
            "tools": [
                {
                    "name": "echo",
                    "description": "Echo the text back.",
                    "inputSchema": ECHO.input_schema,
                },
                {
                    "name": "refuse",
                    "description": "Always fails with a domain error.",
                    "inputSchema": REFUSE.input_schema,
                },
                {
                    "name": "describe",
                    "description": "The credential of the call.",
                    "inputSchema": DESCRIBE.input_schema,
                },
                {
                    "name": "sign",
                    "description": "Sign the text as an agent.",
                    "inputSchema": SIGN.input_schema,
                },
            ]
        }

    def test_a_write_tool_lists_as_agent_as_required(self) -> None:
        tools = _call("tools/list")["result"]["tools"]
        schema = next(t["inputSchema"] for t in tools if t["name"] == "sign")

        assert schema["properties"]["as_agent"] == AS_AGENT_PROPERTY
        assert schema["required"] == ["text", "as_agent"]

    def test_a_workspace_token_sees_the_same_tools(self) -> None:
        # Every tool runs for either credential, so a client keeps one tool
        # list whatever it holds.
        assert _call("tools/list", session=workspace_session()) == _call("tools/list")


@pytest.mark.unit
class TestToolsCall:
    def test_returns_the_handler_output_as_structured_and_text_content(self) -> None:
        result = _call("tools/call", {"name": "echo", "arguments": {"text": "hi"}})["result"]

        assert result == {
            "content": [{"type": "text", "text": json.dumps({"workspace_id": 3, "text": "hi"})}],
            "structuredContent": {"workspace_id": 3, "text": "hi"},
            "isError": False,
        }

    def test_treats_missing_arguments_as_empty(self) -> None:
        result = _call("tools/call", {"name": "refuse"})["result"]

        assert result["isError"] is True

    def test_returns_a_domain_error_as_a_tool_error(self) -> None:
        result = _call("tools/call", {"name": "refuse", "arguments": {}})["result"]

        assert result == {
            "content": [{"type": "text", "text": "Board name is required."}],
            "isError": True,
        }

    def test_returns_invalid_arguments_as_a_tool_error(self) -> None:
        result = _call("tools/call", {"name": "echo", "arguments": {"text": 5}})["result"]

        assert result == {
            "content": [{"type": "text", "text": "'text' must be a string."}],
            "isError": True,
        }

    def test_rejects_an_unknown_tool(self) -> None:
        response = _call("tools/call", {"name": "drop_tables", "arguments": {}})

        assert response["error"] == {"code": INVALID_PARAMS, "message": "Unknown tool: drop_tables"}

    def test_a_read_runs_for_a_workspace_token_in_its_workspace(self) -> None:
        # Reads are identity-free (K31.2): the credential's workspace is all
        # they get.
        params = {"name": "echo", "arguments": {"text": "hi"}}

        result = _call("tools/call", params, session=workspace_session(workspace_id=9))["result"]

        assert result["structuredContent"] == {"workspace_id": 9, "text": "hi"}

    def test_a_tool_reading_the_session_runs_for_a_workspace_token(self) -> None:
        params = {"name": "describe", "arguments": {}}

        result = _call("tools/call", params, session=workspace_session(workspace_id=9))["result"]

        assert result["structuredContent"] == {"workspace_id": 9, "scope": "workspace"}

    def test_a_tool_reading_the_session_runs_for_an_agent_token_too(self) -> None:
        params = {"name": "describe", "arguments": {}}

        result = _call("tools/call", params)["result"]

        assert result["structuredContent"] == {"workspace_id": 3, "scope": "agent"}

    @pytest.mark.parametrize(
        "params",
        [None, {}, {"name": 5}, {"name": "echo", "arguments": ["hi"]}],
    )
    def test_rejects_malformed_params(self, params: JSONObject | None) -> None:
        assert _call("tools/call", params)["error"]["code"] == INVALID_PARAMS


def _sign_call(session: McpSession, arguments: JSONObject) -> JSONObject:
    params = {"name": "sign", "arguments": arguments}
    result: JSONObject = _call("tools/call", params, session=session)["result"]
    return result


def _refused(message: str) -> JSONObject:
    return {"content": [{"type": "text", "text": message}], "isError": True}


@pytest.mark.integration
@pytest.mark.django_db
class TestWriteTools:
    """K31.2: a write acts as the agent `as_agent` names, an agent of the
    credential's workspace, whatever the credential."""

    @pytest.fixture(autouse=True)
    def _no_signatures(self) -> None:
        SIGNED.clear()

    def test_a_workspace_token_acts_as_the_named_agent(self) -> None:
        agent = AgentFactory.create(name="Reviewer")
        session = workspace_session(workspace_id=agent.workspace_id)

        result = _sign_call(session, {"text": "hi", "as_agent": agent.id})

        # The handler gets the agent, and the arguments without as_agent.
        assert result["structuredContent"] == {
            "agent": agent.id,
            "name": "Reviewer",
            "arguments": {"text": "hi"},
        }

    def test_an_agent_token_acts_as_the_named_agent_not_its_owner(self) -> None:
        owner = AgentFactory.create(name="Owner")
        other = AgentFactory.create(workspace_id=owner.workspace_id, name="Other")

        result = _sign_call(agent_session(owner), {"text": "hi", "as_agent": other.id})

        assert result["structuredContent"]["agent"] == other.id

    @pytest.mark.parametrize("kind", ["agent_token", "workspace_token"])
    def test_a_write_without_as_agent_never_reaches_the_handler(self, kind: str) -> None:
        owner = AgentFactory.create()
        session = (
            agent_session(owner)
            if kind == "agent_token"
            else workspace_session(workspace_id=owner.workspace_id)
        )

        result = _sign_call(session, {"text": "hi"})

        assert result == _refused(MISSING_AS_AGENT)
        assert SIGNED == []

    def test_a_null_as_agent_is_a_missing_one(self) -> None:
        owner = AgentFactory.create()

        assert _sign_call(agent_session(owner), {"text": "hi", "as_agent": None}) == _refused(
            MISSING_AS_AGENT
        )

    @pytest.mark.parametrize("bad", [0, -1, "7", True, 1.5, [7], {"id": 7}])
    def test_a_malformed_as_agent_never_reaches_the_handler(self, bad: object) -> None:
        owner = AgentFactory.create()

        result = _sign_call(agent_session(owner), {"text": "hi", "as_agent": bad})

        assert result == _refused(INVALID_AS_AGENT)
        assert SIGNED == []

    def test_an_agent_of_another_workspace_never_reaches_the_handler(self) -> None:
        owner, foreign = AgentFactory.create(), AgentFactory.create()

        result = _sign_call(agent_session(owner), {"text": "hi", "as_agent": foreign.id})

        assert result == _refused(UNKNOWN_AS_AGENT.format(agent_id=foreign.id))
        assert SIGNED == []

    def test_the_other_arguments_are_still_checked(self) -> None:
        owner = AgentFactory.create()

        result = _sign_call(agent_session(owner), {"text": 5, "as_agent": owner.id})

        assert result == _refused("'text' must be a string.")
        assert SIGNED == []


@pytest.mark.unit
class TestEnvelope:
    def test_rejects_an_unknown_method(self) -> None:
        response = _call("resources/list")

        assert response == {
            "jsonrpc": "2.0",
            "id": 1,
            "error": {"code": METHOD_NOT_FOUND, "message": "Method not found: resources/list"},
        }

    def test_does_not_answer_a_notification(self) -> None:
        message = {"jsonrpc": "2.0", "method": "notifications/initialized"}

        assert handle_message(message, agent_session(), TOOLS) is None

    def test_does_not_answer_a_response_from_the_client(self) -> None:
        message = {"jsonrpc": "2.0", "id": 4, "result": {}}

        assert handle_message(message, agent_session(), TOOLS) is None

    @pytest.mark.parametrize(
        "message",
        [
            [],
            "ping",
            {"id": 1, "method": "ping"},
            {"jsonrpc": "1.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "id": 1, "method": 5},
            {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": [1]},
        ],
    )
    def test_rejects_an_invalid_request(self, message: object) -> None:
        response = handle_message(message, agent_session(), TOOLS)

        assert response is not None
        assert response["error"]["code"] == INVALID_REQUEST

    def test_keeps_the_request_id_on_an_invalid_request(self) -> None:
        response = handle_message(
            {"jsonrpc": "1.0", "id": 8, "method": "ping"}, agent_session(), TOOLS
        )

        assert response is not None
        assert response["id"] == 8

    def test_answers_a_batch_with_invalid_request(self) -> None:
        # JSON-RPC batches were removed from MCP in 2025-06-18.
        batch = [{"jsonrpc": "2.0", "id": 1, "method": "ping"}]

        assert handle_message(batch, agent_session(), TOOLS) == {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": INVALID_REQUEST, "message": "Invalid Request"},
        }

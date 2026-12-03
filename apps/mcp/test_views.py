import asyncio
import json
import threading
import time
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

import pytest
from django.test import AsyncClient, Client

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.agents.usecases import (
    authenticate_token,
    generate_agent_token,
    issue_workspace_token,
    revoke_agent_token,
    revoke_workspace_token,
    rotate_workspace_token,
)
from apps.mcp import auth
from apps.mcp.acting import MISSING_AS_AGENT
from apps.mcp.protocol import LATEST_PROTOCOL_VERSION, PARSE_ERROR
from apps.tasks.factories import TaskFactory
from apps.workspaces.factories import MembershipFactory, a_person

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse

    from apps.agents.models import Agent

PING = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
# K107 D9: every 401 points at the resource metadata, built from the public
# base URL (the autouse fixture below fixes it for these tests).
BASE = "https://kanban.example.com"
METADATA = f'resource_metadata="{BASE}/.well-known/oauth-protected-resource/mcp", scope="mcp"'
CHALLENGE = f'Bearer realm="Symban", {METADATA}'
INVALID_TOKEN_CHALLENGE = f'{CHALLENGE}, error="invalid_token"'
TOOLS_LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
PROMPTS_GET = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "prompts/get",
    "params": {"name": "setup_process"},
}


@pytest.fixture(autouse=True)
def public_base_url(settings: Any) -> None:
    settings.PUBLIC_BASE_URL = BASE


@pytest.fixture
def agent() -> "Agent":
    return AgentFactory.create(name="Reviewer")


@pytest.fixture
def token(agent: "Agent") -> str:
    return generate_agent_token.execute(agent.workspace_id, agent.id)


def _post(
    client: Client, path: str, body: object, headers: dict[str, str] | None = None
) -> "_MonkeyPatchedWSGIResponse":
    return client.post(
        path, data=json.dumps(body), content_type="application/json", headers=headers
    )


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.integration
@pytest.mark.django_db
class TestAuthentication:
    def test_accepts_a_bearer_token(self, client: Client, token: str) -> None:
        response = _post(client, "/mcp", PING, headers=_bearer(token))

        assert response.status_code == 200
        assert response.json() == {"jsonrpc": "2.0", "id": 1, "result": {}}

    def test_prompts_need_a_token_like_tools(self, client: Client) -> None:
        response = _post(client, "/mcp", PROMPTS_GET)

        assert response.status_code == 401
        assert response["WWW-Authenticate"] == CHALLENGE

    def test_a_workspace_token_gets_the_setup_process_prompt(
        self, client: Client, agent: "Agent"
    ) -> None:
        issued = issue_workspace_token.execute(agent.workspace_id, "Claude", a_person())

        response = _post(client, "/mcp", PROMPTS_GET, headers=_bearer(issued.raw))

        assert response.status_code == 200
        [message] = response.json()["result"]["messages"]
        assert message["content"]["text"].startswith("Help me set up my process in Symban.")

    def test_rejects_a_token_in_the_query_string(self, client: Client, token: str) -> None:
        # A token in a URL leaks into proxy and access logs: header only.
        response = _post(client, f"/mcp?token={token}", PING)

        assert response.status_code == 401
        assert response["WWW-Authenticate"] == CHALLENGE

    def test_rejects_a_token_in_the_path(self, client: Client, token: str) -> None:
        # The /mcp/t/<token> route no longer exists, so no view reads the token.
        response = _post(client, f"/mcp/t/{token}", PING)

        assert response.status_code == 404

    def test_acts_as_the_agent_of_the_token(
        self, client: Client, agent: "Agent", token: str
    ) -> None:
        call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "whoami"}}

        response = _post(client, "/mcp", call, headers=_bearer(token))

        token_id = authenticate_token.execute(token).credential_id
        assert response.json()["result"]["structuredContent"] == {
            "id": agent.id,
            "name": "Reviewer",
            "workspace_id": agent.workspace_id,
            "color": "orange",
            "credential": {"kind": "agent_token", "id": token_id, "scope": "agent"},
            "playbook": {"board_id": agent.board_id, "version": 0, "updated_at": None},
            "acting_as": {
                "id": agent.id,
                "name": "Reviewer",
                "color": "orange",
                "archived": False,
                "role": {"version": 0, "content": ""},
                "board": {"id": agent.board_id, "name": agent.board.name},
                "playbook": {"board_id": agent.board_id, "version": 0, "updated_at": None},
            },
        }

    @pytest.mark.parametrize(
        ("path", "headers"),
        [
            ("/mcp", {}),
            ("/mcp", {"Authorization": "Basic abc"}),
        ],
    )
    def test_rejects_a_missing_token_and_says_how_to_send_one(
        self, client: Client, path: str, headers: dict[str, str]
    ) -> None:
        response = _post(client, path, TOOLS_LIST, headers)

        assert response.status_code == 401
        assert response["WWW-Authenticate"] == CHALLENGE
        assert response.json() == {
            "error": "Missing token. Send it as 'Authorization: Bearer <token>'."
        }

    def test_the_challenge_is_the_plain_realm_while_oauth_is_off(
        self, client: Client, settings: Any
    ) -> None:
        # No public base URL (oauth.I001): nothing to point a client at.
        settings.PUBLIC_BASE_URL = ""

        missing = _post(client, "/mcp", TOOLS_LIST)
        unknown = _post(client, "/mcp", TOOLS_LIST, _bearer("wrong"))

        assert missing["WWW-Authenticate"] == 'Bearer realm="Symban"'
        assert unknown["WWW-Authenticate"] == 'Bearer realm="Symban", error="invalid_token"'

    @pytest.mark.usefixtures("token")
    def test_rejects_an_unknown_token(self, client: Client) -> None:
        response = _post(client, "/mcp", TOOLS_LIST, _bearer("wrong"))

        assert response.status_code == 401
        assert response["WWW-Authenticate"] == INVALID_TOKEN_CHALLENGE
        assert response.json() == {"error": "Invalid or revoked token."}
        assert b"whoami" not in response.content

    def test_rejects_a_revoked_token(self, client: Client, agent: "Agent", token: str) -> None:
        revoke_agent_token.execute(agent.workspace_id, agent.id)

        response = _post(client, "/mcp", PING, headers=_bearer(token))

        assert response.status_code == 401
        assert response.json() == {"error": "Invalid or revoked token."}

    def test_rejects_the_previous_token_after_a_new_one_is_generated(
        self, client: Client, agent: "Agent", token: str
    ) -> None:
        new_token = generate_agent_token.execute(agent.workspace_id, agent.id)

        assert _post(client, "/mcp", PING, headers=_bearer(token)).status_code == 401
        assert _post(client, "/mcp", PING, headers=_bearer(new_token)).status_code == 200

    def test_is_not_redirected_to_the_login_page(self, client: Client) -> None:
        # LoginRequiredMiddleware must not apply: agents have no session.
        assert _post(client, "/mcp", PING).status_code == 401

    def test_needs_no_csrf_token(self, token: str) -> None:
        # Authenticated by the agent token instead (see views.mcp_view).
        client = Client(enforce_csrf_checks=True)

        assert _post(client, "/mcp", PING, headers=_bearer(token)).status_code == 200


def _call_tool(
    client: Client, token: str, name: str, arguments: dict[str, object] | None = None
) -> "_MonkeyPatchedWSGIResponse":
    params = {"name": name, "arguments": arguments or {}}
    call = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": params}
    return _post(client, "/mcp", call, headers=_bearer(token))


def _whoami(client: Client, token: str) -> dict[str, object]:
    response = _call_tool(client, token, "whoami")
    assert response.status_code == 200
    content: dict[str, object] = response.json()["result"]["structuredContent"]
    return content


@pytest.mark.integration
@pytest.mark.django_db
class TestWorkspaceTokens:
    """K31.1: workspace-scoped MCP tokens, many per workspace, next to the
    agents' own tokens."""

    def test_each_of_several_workspace_tokens_authenticates_the_workspace(
        self, client: Client, agent: "Agent"
    ) -> None:
        person = a_person()
        claude = issue_workspace_token.execute(agent.workspace_id, "Claude", person)
        codex = issue_workspace_token.execute(agent.workspace_id, "Codex", person)

        for issued in (claude, codex):
            assert _whoami(client, issued.raw) == {
                "id": None,
                "name": None,
                "workspace_id": agent.workspace_id,
                "color": None,
                "credential": {"kind": "workspace_token", "id": issued.id, "scope": "workspace"},
                "playbook": {"board_id": agent.board_id, "version": 0, "updated_at": None},
                "acting_as": None,
            }

    def test_revoking_one_leaves_the_others_and_the_agent_token_working(
        self, client: Client, agent: "Agent", token: str
    ) -> None:
        person = a_person()
        doomed = issue_workspace_token.execute(agent.workspace_id, "old", person)
        kept = issue_workspace_token.execute(agent.workspace_id, "Claude", person)

        revoke_workspace_token.execute(agent.workspace_id, doomed.id, person)

        response = _post(client, "/mcp", PING, headers=_bearer(doomed.raw))
        assert response.status_code == 401
        assert response.json() == {"error": "Invalid or revoked token."}
        assert _post(client, "/mcp", PING, headers=_bearer(kept.raw)).status_code == 200
        assert _whoami(client, token)["id"] == agent.id

    def test_rotating_one_replaces_it_and_leaves_its_siblings_working(
        self, client: Client, agent: "Agent", token: str
    ) -> None:
        person = a_person()
        old = issue_workspace_token.execute(agent.workspace_id, "Claude", person)
        sibling = issue_workspace_token.execute(agent.workspace_id, "Codex", person)

        new = rotate_workspace_token.execute(agent.workspace_id, old.id, person)

        assert _post(client, "/mcp", PING, headers=_bearer(old.raw)).status_code == 401
        assert _whoami(client, new.raw)["credential"] == {
            "kind": "workspace_token",
            "id": new.id,
            "scope": "workspace",
        }
        assert _post(client, "/mcp", PING, headers=_bearer(sibling.raw)).status_code == 200
        assert _whoami(client, token)["id"] == agent.id

    def test_a_workspace_token_writes_as_the_agent_it_names(
        self, client: Client, agent: "Agent"
    ) -> None:
        # K31.2: the credential decides the workspace, as_agent who acts.
        # Issued by a person of the workspace, whom create_board makes the
        # new board's member (K395.7).
        person = MembershipFactory.create(workspace_id=agent.workspace_id).user
        shared = issue_workspace_token.execute(agent.workspace_id, "", Actor.person(person.pk))
        arguments: dict[str, object] = {"name": "Launch", "template": "blank", "event_id": "b-1"}

        # K65: create_board itself takes an optional as_agent; a board write
        # does not.
        refused = _call_tool(
            client,
            shared.raw,
            "update_board",
            {"board_id": agent.board_id, "name": "Ops", "event_id": "r-1"},
        )
        created = _call_tool(
            client, shared.raw, "create_board", {**arguments, "as_agent": agent.id}
        )

        assert refused.json()["result"] == {
            "content": [{"type": "text", "text": MISSING_AS_AGENT}],
            "isError": True,
        }
        assert created.json()["result"]["isError"] is False
        listed = _call_tool(client, shared.raw, "list_boards")
        boards = listed.json()["result"]["structuredContent"]["boards"]
        # Besides the agent's own board (K57.1).
        assert "Launch" in [board["name"] for board in boards]

    def test_the_401_never_echoes_the_token(self, client: Client, agent: "Agent") -> None:
        shared = issue_workspace_token.execute(agent.workspace_id, "", a_person())
        revoke_workspace_token.execute(agent.workspace_id, shared.id, a_person())

        response = _post(client, "/mcp", PING, headers=_bearer(shared.raw))

        assert response.status_code == 401
        body = response.content.decode() + str(response.headers)
        assert shared.raw not in body and shared.raw[4:14] not in body


@pytest.mark.integration
@pytest.mark.django_db
class TestTransport:
    def test_initializes_a_session_less_connection(self, client: Client, token: str) -> None:
        initialize = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": LATEST_PROTOCOL_VERSION, "capabilities": {}},
        }

        response = _post(client, "/mcp", initialize, headers=_bearer(token))

        assert response["Content-Type"] == "application/json"
        assert response.json()["result"]["protocolVersion"] == LATEST_PROTOCOL_VERSION
        assert "Mcp-Session-Id" not in response

    def test_lists_the_registered_tools(self, client: Client, token: str) -> None:
        response = _post(client, "/mcp", TOOLS_LIST, headers=_bearer(token))

        assert "whoami" in [tool["name"] for tool in response.json()["result"]["tools"]]

    def test_accepts_a_notification_with_202_and_no_body(self, client: Client, token: str) -> None:
        notification = {"jsonrpc": "2.0", "method": "notifications/initialized"}

        response = _post(client, "/mcp", notification, headers=_bearer(token))

        assert response.status_code == 202
        assert response.content == b""

    def test_answers_invalid_json_with_a_parse_error(self, client: Client, token: str) -> None:
        response = client.post(
            "/mcp", data="{not json", content_type="application/json", headers=_bearer(token)
        )

        assert response.status_code == 400
        assert response.json() == {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": PARSE_ERROR, "message": "Parse error"},
        }

    @pytest.mark.parametrize("method", ["get", "delete", "put"])
    def test_offers_no_stream_and_no_session_to_delete(
        self, client: Client, token: str, method: str
    ) -> None:
        # GET would open a server-to-client SSE stream; DELETE would end a
        # session. The server has neither (MCP Streamable HTTP allows 405).
        response = getattr(client, method)("/mcp", headers=_bearer(token))

        assert response.status_code == 405
        assert response["Allow"] == "POST"

    def test_rejects_a_foreign_origin(self, client: Client, token: str) -> None:
        # MCP Streamable HTTP: servers must validate Origin (DNS rebinding).
        headers = {**_bearer(token), "Origin": "https://evil.example"}

        response = _post(client, "/mcp", PING, headers=headers)

        assert response.status_code == 403

    def test_accepts_an_origin_from_allowed_hosts(self, client: Client, token: str) -> None:
        headers = {**_bearer(token), "Origin": "http://localhost:6274"}

        response = _post(client, "/mcp", PING, headers=headers)

        assert response.status_code == 200


@pytest.mark.integration
@pytest.mark.django_db
class TestBodySize:
    """K85: an attachment travels as base64 in the JSON-RPC body, so /mcp
    reads up to 8 MB, above Django's 2.5 MB default (which stays for every
    other view)."""

    def test_accepts_a_body_above_the_django_default(self, client: Client, token: str) -> None:
        padding = "x" * (6 * 1024 * 1024)
        call = {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {"_meta": {"pad": padding}}}

        response = _post(client, "/mcp", call, headers=_bearer(token))

        assert response.status_code == 200
        assert response.json() == {"jsonrpc": "2.0", "id": 1, "result": {}}

    def test_refuses_a_body_above_8_mb(self, client: Client, token: str) -> None:
        padding = "x" * (8 * 1024 * 1024)
        call = {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {"_meta": {"pad": padding}}}

        response = _post(client, "/mcp", call, headers=_bearer(token))

        assert response.status_code == 413
        assert response.json() == {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Request body too large (max 8 MB)."},
        }

    def test_a_unicode_digit_content_length_is_not_a_server_error(
        self, client: Client, token: str
    ) -> None:
        # K192: "²".isdigit() is True and int("²") raised, a 500. Django reads
        # such a length as 0, so the body is empty: a JSON-RPC parse error.
        client.raise_request_exception = False

        response = client.post(
            "/mcp",
            data=json.dumps(PING),
            content_type="application/json",
            headers=_bearer(token),
            CONTENT_LENGTH="²",
        )

        assert response.status_code == 400
        assert response.json()["error"]["code"] == PARSE_ERROR

    def test_other_views_keep_the_django_limit(self, client: Client) -> None:
        body = "email=a%40b.c&password=" + "y" * (3 * 1024 * 1024)

        response = client.post(
            "/login/", data=body, content_type="application/x-www-form-urlencoded"
        )

        assert response.status_code == 400


@pytest.fixture
def stalled(monkeypatch: pytest.MonkeyPatch) -> Iterator[threading.Event]:
    """Every MCP call waits on the returned Event at its first query, the
    token lookup, like a call stuck on a dead database connection (K243).
    So the 503 goes out before the view has read the body (K262). Released
    at the end so no thread is left waiting."""
    release = threading.Event()
    open_session = auth.open_session

    def stuck(raw_token: str) -> Any:
        release.wait(timeout=3)
        return open_session(raw_token)

    monkeypatch.setattr(auth, "open_session", stuck)
    yield release
    release.set()


async def _apost(token: str, body: object) -> Any:
    return await AsyncClient().post(
        "/mcp", data=json.dumps(body), content_type="application/json", headers=_bearer(token)
    )


async def _drain() -> None:
    """Wait for the call the 503 left running, so the loop does not cancel it."""
    await asyncio.gather(*(asyncio.all_tasks() - {asyncio.current_task()}))


def _comment_call(task_id: int, agent_id: int) -> dict[str, object]:
    arguments = {
        "task_id": task_id,
        "text": "Late but done",
        "event_id": "late-1",
        "as_agent": agent_id,
    }
    params = {"name": "add_comment", "arguments": arguments}
    return {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": params}


def _comments(token: str, task_id: int) -> list[str]:
    """The task's comments, read the way an agent reads them."""
    response = _call_tool(Client(), token, "list_activity", {"task_id": task_id})
    entries = response.json()["result"]["structuredContent"]["activity"]
    return [entry["text"] for entry in entries if entry["kind"] == "comment"]


# transaction=True: under ASGI the view runs in a thread of its own, which
# must see the token and task this test commits.
@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestDeadline:
    """K243 (S1): over ASGI a call stuck past MCP_REQUEST_TIMEOUT_SECONDS gets
    a 503 the agent retries with the same event_id."""

    @pytest.fixture
    def short_deadline(self, settings: Any) -> Any:
        """Only for the stuck call: a call that is merely slow on a loaded
        machine would get its 503 too (K262)."""
        settings.MCP_REQUEST_TIMEOUT_SECONDS = 0.2
        return settings

    @pytest.mark.usefixtures("short_deadline")
    def test_a_stuck_tool_call_gets_a_503_in_under_a_second(
        self, token: str, stalled: threading.Event
    ) -> None:
        call = {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "whoami"}}

        async def run() -> tuple[Any, float]:
            start = time.perf_counter()
            response = await _apost(token, call)
            elapsed = time.perf_counter() - start
            stalled.set()
            await _drain()
            return response, elapsed

        response, elapsed = asyncio.run(run())

        assert elapsed < 1
        assert response.status_code == 503
        assert response["Retry-After"] == "1"
        assert response.json() == {
            "jsonrpc": "2.0",
            "id": 5,
            "error": {
                "code": -32603,
                "message": (
                    "Request timed out on the server after 0.2 s; retry (same event_id for writes)."
                ),
            },
        }

    def test_replay_of_a_write_that_timed_out_applies_it_once(
        self, agent: "Agent", token: str, stalled: threading.Event, short_deadline: Any
    ) -> None:
        task = TaskFactory.create(column__board=agent.board)
        call = _comment_call(task.id, agent.id)

        async def time_out_then_finish() -> Any:
            response = await _apost(token, call)
            stalled.set()
            await _drain()
            return response

        timed_out = asyncio.run(time_out_then_finish())
        # The call went on after its 503 and wrote the comment.
        applied_late = _comments(token, task.id)
        # The retry comes once the database is back: the usual deadline.
        short_deadline.MCP_REQUEST_TIMEOUT_SECONDS = 30.0
        retried = asyncio.run(_apost(token, call))

        assert timed_out.status_code == 503
        assert applied_late == ["Late but done"]
        assert retried.status_code == 200
        assert retried.json()["result"]["isError"] is False, retried.json()
        assert _comments(token, task.id) == ["Late but done"]

    def test_a_fast_call_answers_as_before(self, token: str) -> None:
        response = asyncio.run(_apost(token, PING))

        assert response.status_code == 200
        assert response.json() == {"jsonrpc": "2.0", "id": 1, "result": {}}

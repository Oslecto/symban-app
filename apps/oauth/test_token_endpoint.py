"""K107.1: the token endpoint and /mcp with an OAuth access token, driven
over HTTP. The authorization code is written the way the approval screen
(K107.2) stores it; everything after it is the real flow: PKCE exchange,
/mcp calls, refresh rotation, reuse detection, RFC 7009 revocation."""

import base64
import hashlib
import itertools
import json
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.test import Client
from oauth2_provider.models import AccessToken, Application, RefreshToken

from apps.agents.factories import AgentFactory
from apps.agents.models import WorkspaceToken
from apps.boards.models import Board
from apps.oauth.factories import (
    REDIRECT_URI,
    ApplicationFactory,
    access_token,
    authorization_code,
    oauth_connection,
    pkce_pair,
)
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Activity, Task
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory
from apps.workspaces.models import Membership

JSONObject = dict[str, Any]
_ids = itertools.count(1)
BASE = "https://kanban.example.com"
INVALID_TOKEN_CHALLENGE = (
    f'Bearer realm="Symban", resource_metadata="{BASE}/.well-known/oauth-protected-resource'
    '/mcp", scope="mcp", error="invalid_token"'
)


@pytest.fixture(autouse=True)
def public_base_url(settings: Any) -> None:
    settings.PUBLIC_BASE_URL = BASE


class World:
    """A workspace with a task, an agent, and a person's OAuth connection."""

    def __init__(self) -> None:
        self.task = TaskFactory.create(position=0)
        self.workspace_id = self.task.column.board.workspace_id
        self.agent = AgentFactory.create(workspace_id=self.workspace_id, name="Coder")
        person = MembershipFactory.create(workspace_id=self.workspace_id).user_id
        self.person_id = person
        application = ApplicationFactory.create()
        self.connection = oauth_connection(self.workspace_id, person, application)
        self.client_id = application.client_id

    def leave(self, how: str) -> None:
        """The approver is deactivated, or moves to another workspace."""
        person_id = self.person_id
        if how == "deactivate":
            User.objects.filter(pk=person_id).update(is_active=False)
        else:
            Membership.objects.filter(user_id=person_id).update(workspace=WorkspaceFactory.create())

    def code(self, challenge: str, resource: list[str] | None = None) -> str:
        return authorization_code(self.connection, challenge, resource=resource)


@pytest.fixture
def world(db: None) -> World:
    return World()


def _token(client: Client, **fields: str) -> Any:
    return client.post("/oauth/token/", data=fields)


def _exchange(client: Client, world: World, **extra: str) -> JSONObject:
    verifier, challenge = pkce_pair()
    response = _token(
        client,
        grant_type="authorization_code",
        code=world.code(challenge),
        redirect_uri=REDIRECT_URI,
        client_id=world.client_id,
        code_verifier=verifier,
        **extra,
    )
    assert response.status_code == 200, response.content
    body: JSONObject = response.json()
    return body


def _error(response: Any) -> str:
    # The toolkit checks `resource` while saving the token, past oauthlib's
    # error handling, so that answer carries the JSON without its
    # Content-Type (its own invalid_target does the same). Read the body.
    error: str = json.loads(response.content)["error"]
    return error


def _basic(client_id: str, secret: str) -> str:
    return "Basic " + base64.b64encode(f"{client_id}:{secret}".encode()).decode()


def _refresh(client: Client, world: World, refresh: str) -> Any:
    return _token(
        client, grant_type="refresh_token", refresh_token=refresh, client_id=world.client_id
    )


def _mcp(client: Client, token: str, method: str, params: JSONObject | None = None) -> Any:
    message = {"jsonrpc": "2.0", "id": next(_ids), "method": method, "params": params or {}}
    return client.post(
        "/mcp",
        data=json.dumps(message),
        content_type="application/json",
        headers={"Authorization": f"Bearer {token}"},
    )


def _call(client: Client, token: str, tool: str, arguments: JSONObject) -> JSONObject:
    response = _mcp(client, token, "tools/call", {"name": tool, "arguments": arguments})
    assert response.status_code == 200, response.content
    result: JSONObject = response.json()["result"]
    return result


def _ok(client: Client, token: str, tool: str, arguments: JSONObject) -> JSONObject:
    result = _call(client, token, tool, arguments)
    assert result["isError"] is False, result["content"]
    content: JSONObject = result["structuredContent"]
    return content


@pytest.mark.integration
class TestCodeExchange:
    def test_issues_prefixed_tokens_stored_only_as_their_checksum(
        self, client: Client, world: World
    ) -> None:
        body = _exchange(client, world)

        assert body["access_token"].startswith("symo_") and len(body["access_token"]) == 48
        assert body["refresh_token"].startswith("symr_") and len(body["refresh_token"]) == 48
        assert (body["token_type"], body["expires_in"], body["scope"]) == ("Bearer", 3600, "mcp")
        stored = AccessToken.objects.get()
        assert stored.token == ""
        assert stored.token_checksum == hashlib.sha256(body["access_token"].encode()).hexdigest()
        assert RefreshToken.objects.get().token == ""

    def test_a_wrong_code_verifier_gets_no_token(self, client: Client, world: World) -> None:
        _, challenge = pkce_pair()
        wrong_verifier, _ = pkce_pair()

        response = _token(
            client,
            grant_type="authorization_code",
            code=world.code(challenge),
            redirect_uri=REDIRECT_URI,
            client_id=world.client_id,
            code_verifier=wrong_verifier,
        )

        assert (response.status_code, response.json()["error"]) == (400, "invalid_grant")
        assert AccessToken.objects.count() == 0

    def test_a_missing_code_verifier_gets_no_token(self, client: Client, world: World) -> None:
        _, challenge = pkce_pair()

        response = _token(
            client,
            grant_type="authorization_code",
            code=world.code(challenge),
            redirect_uri=REDIRECT_URI,
            client_id=world.client_id,
        )

        assert response.status_code == 400
        assert AccessToken.objects.count() == 0

    def test_a_code_is_good_once(self, client: Client, world: World) -> None:
        verifier, challenge = pkce_pair()
        fields = {
            "grant_type": "authorization_code",
            "code": world.code(challenge),
            "redirect_uri": REDIRECT_URI,
            "client_id": world.client_id,
            "code_verifier": verifier,
        }
        assert _token(client, **fields).status_code == 200

        replay = _token(client, **fields)

        assert (replay.status_code, replay.json()["error"]) == (400, "invalid_grant")
        assert AccessToken.objects.count() == 1

    def test_the_mcp_resource_is_accepted(self, client: Client, world: World) -> None:
        body = _exchange(client, world, resource=f"{BASE}/mcp")

        assert AccessToken.objects.get().resource == [f"{BASE}/mcp"]
        assert _mcp(client, body["access_token"], "tools/list").status_code == 200

    def test_any_other_resource_is_an_invalid_target(self, client: Client, world: World) -> None:
        # D7: the toolkit only checks the URI's shape; this server protects /mcp alone.
        verifier, challenge = pkce_pair()

        response = _token(
            client,
            grant_type="authorization_code",
            code=world.code(challenge),
            redirect_uri=REDIRECT_URI,
            client_id=world.client_id,
            code_verifier=verifier,
            resource="https://other.example.com/api",
        )

        assert (response.status_code, _error(response)) == (400, "invalid_target")
        assert AccessToken.objects.count() == 0

    def test_a_foreign_resource_inherited_from_the_grant_is_an_invalid_target(
        self, client: Client, world: World
    ) -> None:
        verifier, challenge = pkce_pair()

        response = _token(
            client,
            grant_type="authorization_code",
            code=world.code(challenge, resource=["https://other.example.com/api"]),
            redirect_uri=REDIRECT_URI,
            client_id=world.client_id,
            code_verifier=verifier,
        )

        assert (response.status_code, _error(response)) == (400, "invalid_target")

    def test_the_endpoint_is_gone_while_oauth_is_off(
        self, client: Client, world: World, settings: Any
    ) -> None:
        settings.PUBLIC_BASE_URL = ""

        assert _token(client, grant_type="refresh_token").status_code == 404
        assert client.post("/oauth/revoke/", data={"token": "x"}).status_code == 404


@pytest.mark.integration
class TestOnlyTheCodeFlow:
    """Review of #192: OAUTH2_GRANT_TYPES_SUPPORTED only shapes the metadata;
    the token endpoint must itself refuse every grant without a person."""

    @pytest.mark.parametrize(
        ("grant_type", "dot_grant", "fields"),
        [
            pytest.param(
                "client_credentials",
                Application.GRANT_CLIENT_CREDENTIALS,
                {},
                id="client_credentials",
            ),
            pytest.param(
                "password",
                Application.GRANT_PASSWORD,
                {"username": "ana", "password": "pw-for-test"},  # pragma: allowlist secret
                id="password",
            ),
        ],
    )
    def test_refuses_grants_that_need_no_consent(
        self, client: Client, db: None, grant_type: str, dot_grant: str, fields: dict[str, str]
    ) -> None:
        # A real account for the password grant: only the grant check refuses it.
        User.objects.create_user("ana", password="pw-for-test")  # pragma: allowlist secret
        app = ApplicationFactory.create(
            client_type=Application.CLIENT_CONFIDENTIAL,
            authorization_grant_type=dot_grant,
            client_secret="s3cret-for-test",  # pragma: allowlist secret
            hash_client_secret=True,
        )

        response = client.post(
            "/oauth/token/",
            data={"grant_type": grant_type, **fields},
            headers={"Authorization": _basic(app.client_id, "s3cret-for-test")},
        )

        assert response.status_code in {400, 401}, response.content
        assert _error(response) in {"unauthorized_client", "unsupported_grant_type"}
        assert AccessToken.objects.count() == 0


@pytest.mark.integration
class TestThePersonMustStillBelong:
    """Review of #192: the toolkit does not check `is_active`, nor that the
    approver is still in the connection's workspace."""

    @pytest.mark.parametrize("leave", ["deactivate", "move"])
    def test_refresh_is_refused(self, client: Client, world: World, leave: str) -> None:
        tokens = _exchange(client, world)
        world.leave(leave)

        response = _refresh(client, world, tokens["refresh_token"])

        assert (response.status_code, _error(response)) == (400, "invalid_grant")
        assert _mcp(client, tokens["access_token"], "tools/list").status_code == 401

    @pytest.mark.parametrize("leave", ["deactivate", "move"])
    def test_a_code_is_not_exchanged(self, client: Client, world: World, leave: str) -> None:
        verifier, challenge = pkce_pair()
        code = world.code(challenge)
        world.leave(leave)

        response = _token(
            client,
            grant_type="authorization_code",
            code=code,
            redirect_uri=REDIRECT_URI,
            client_id=world.client_id,
            code_verifier=verifier,
        )

        assert (response.status_code, _error(response)) == (400, "invalid_grant")
        assert AccessToken.objects.count() == 0


@pytest.mark.integration
class TestMcpWithAnOAuthToken:
    def test_lists_tools_and_writes_as_an_agent_credited_to_the_connection(
        self, client: Client, world: World
    ) -> None:
        token = _exchange(client, world)["access_token"]

        tools = _mcp(client, token, "tools/list").json()["result"]["tools"]
        _ok(
            client,
            token,
            "add_comment",
            {"task_id": world.task.id, "text": "hi", "event_id": "e1", "as_agent": world.agent.id},
        )

        assert "add_comment" in {tool["name"] for tool in tools}
        comment = Activity.objects.get(task=world.task, kind="comment")
        assert (comment.actor_agent_id, comment.text) == (world.agent.id, "hi")
        assert comment.payload["credential"] == {"kind": "oauth", "id": world.connection.id}
        assert WorkspaceToken.objects.get(id=world.connection.id).last_used_at is not None

    def test_whoami_names_the_connection_with_workspace_scope(
        self, client: Client, world: World
    ) -> None:
        token = _exchange(client, world)["access_token"]

        whoami = _ok(client, token, "whoami", {})

        assert whoami["credential"] == {
            "kind": "oauth",
            "id": world.connection.id,
            "scope": "workspace",
        }
        assert whoami["workspace_id"] == world.workspace_id

    def test_cannot_reach_another_workspace(self, client: Client, world: World) -> None:
        theirs = TaskFactory.create(position=0)
        token = _exchange(client, world)["access_token"]

        result = _call(client, token, "get_task", {"task_id": theirs.id})

        assert result["isError"] is True
        assert result["content"][0]["text"] == "Task not found."

    @pytest.mark.parametrize(
        "spoil",
        [
            pytest.param({"expires_in": -1}, id="expired"),
            pytest.param({"resource": ["https://other.example.com/api"]}, id="other-audience"),
        ],
    )
    def test_an_expired_or_foreign_token_gets_401_with_the_challenge(
        self, client: Client, world: World, spoil: JSONObject
    ) -> None:
        token = access_token(world.connection, **spoil)

        response = _mcp(client, token, "tools/list")

        assert response.status_code == 401
        assert response["WWW-Authenticate"] == INVALID_TOKEN_CHALLENGE
        assert response.json() == {"error": "Invalid or revoked token."}

    def test_a_revoked_connection_ends_its_tokens(self, client: Client, world: World) -> None:
        token = _exchange(client, world)["access_token"]
        WorkspaceToken.objects.filter(id=world.connection.id).update(revoked_at="2026-11-07T00:00Z")

        response = _mcp(client, token, "tools/list")

        assert response.status_code == 401
        assert response["WWW-Authenticate"] == INVALID_TOKEN_CHALLENGE

    def test_a_refresh_token_is_refused_as_a_bearer_token(
        self, client: Client, world: World
    ) -> None:
        # K116.2: `symr_` is neither the static `sym_` nor the access `symo_`
        # scheme, so /mcp never takes the refresh token of a real exchange.
        tokens = _exchange(client, world)

        response = _mcp(client, tokens["refresh_token"], "tools/list")

        assert tokens["refresh_token"].startswith("symr_")
        assert response.status_code == 401
        assert response["WWW-Authenticate"] == INVALID_TOKEN_CHALLENGE
        assert _mcp(client, tokens["access_token"], "tools/list").status_code == 200

    def test_rfc7009_revocation_ends_the_token_presented(
        self, client: Client, world: World
    ) -> None:
        token = _exchange(client, world)["access_token"]

        revoked = client.post("/oauth/revoke/", data={"token": token, "client_id": world.client_id})

        assert revoked.status_code == 200
        assert _mcp(client, token, "tools/list").status_code == 401
        # Only that token: the connection stays for the next approval.
        assert WorkspaceToken.objects.get(id=world.connection.id).revoked_at is None


@pytest.mark.integration
class TestRefresh:
    def test_rotates_both_tokens_and_ends_the_old_access_token(
        self, client: Client, world: World
    ) -> None:
        first = _exchange(client, world)

        response = _refresh(client, world, first["refresh_token"])

        assert response.status_code == 200, response.content
        second = response.json()
        assert second["access_token"].startswith("symo_")
        assert second["refresh_token"].startswith("symr_")
        assert second["refresh_token"] != first["refresh_token"]
        assert _mcp(client, first["access_token"], "tools/list").status_code == 401
        assert _mcp(client, second["access_token"], "tools/list").status_code == 200

    def test_reusing_a_rotated_refresh_token_revokes_the_whole_family(
        self, client: Client, world: World
    ) -> None:
        # D12: the old refresh token presented again means it leaked (or the
        # client lost the answer): every token descended from it dies.
        first = _exchange(client, world)
        second = _refresh(client, world, first["refresh_token"]).json()

        reuse = _refresh(client, world, first["refresh_token"])

        assert (reuse.status_code, reuse.json()["error"]) == (400, "invalid_grant")
        assert _refresh(client, world, second["refresh_token"]).status_code == 400
        assert _mcp(client, second["access_token"], "tools/list").status_code == 401
        # The connection outlives the family: approving again reuses it (D4).
        assert WorkspaceToken.objects.get(id=world.connection.id).revoked_at is None

    def test_replay_after_refresh_keeps_one_comment(self, client: Client, world: World) -> None:
        first = _exchange(client, world)
        comment = {
            "task_id": world.task.id,
            "text": "once",
            "event_id": "evt-refresh",
            "as_agent": world.agent.id,
        }
        original = _ok(client, first["access_token"], "add_comment", comment)
        second = _refresh(client, world, first["refresh_token"]).json()

        replay = _ok(client, second["access_token"], "add_comment", comment)

        assert replay == original
        assert Activity.objects.filter(task=world.task, kind="comment").count() == 1

    def test_replay_after_refresh_keeps_one_board_keyed_by_the_connection(
        self, client: Client, world: World
    ) -> None:
        # K65: create_board without as_agent is keyed by the credential. For
        # OAuth that is the connection, not the hourly access token (D4).
        first = _exchange(client, world)
        board = {"name": "Roadmap", "template": "blank", "event_id": "evt-board"}
        original = _ok(client, first["access_token"], "create_board", board)
        second = _refresh(client, world, first["refresh_token"]).json()

        replay = _ok(client, second["access_token"], "create_board", board)

        assert replay == original
        assert Board.objects.filter(workspace_id=world.workspace_id, name="Roadmap").count() == 1
        assert Task.objects.filter(column__board__name="Roadmap").count() == 0

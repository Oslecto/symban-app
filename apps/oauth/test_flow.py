"""K107.2: the whole OAuth flow a client that holds only the /mcp URL goes
through, over HTTP with Django's test client as the fictitious client:
401 → metadata → registration → sign-in → consent → token → /mcp → refresh
→ replay. Then each way the authorization endpoint refuses a request."""

import base64
import hashlib
import itertools
import json
import secrets
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from django.contrib.auth.models import User
from django.test import Client
from oauth2_provider.models import AccessToken, Application, Grant

from apps.agents.factories import AgentFactory
from apps.agents.models import WorkspaceToken
from apps.dispatches.models import WebhookDelivery
from apps.oauth.factories import access_token
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Activity
from apps.workspaces.factories import MembershipFactory, UserFactory

JSONObject = dict[str, Any]
BASE = "https://kanban.example.com"
CALLBACK = "https://client.example.com/callback"
_ids = itertools.count(1)


@pytest.fixture(autouse=True)
def public_base_url(settings: Any) -> None:
    settings.PUBLIC_BASE_URL = BASE
    settings.OAUTH2_PROVIDER = {**settings.OAUTH2_PROVIDER, "OIDC_ISS_ENDPOINT": BASE}
    settings.OAUTH2_PROVIDER["OAUTH2_PROTECTED_RESOURCE_IDENTIFIER"] = f"{BASE}/mcp"


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge.decode().rstrip("=")


class Person:
    """A member of a workspace with a task and an agent, signed in."""

    def __init__(self, client: Client) -> None:
        self.task = TaskFactory.create(position=0)
        self.workspace_id = self.task.column.board.workspace_id
        self.agent = AgentFactory.create(workspace_id=self.workspace_id, name="Coder")
        self.user: User = UserFactory.create(email="ana@example.com")
        MembershipFactory.create(workspace_id=self.workspace_id, user=self.user)
        self.client = client


@pytest.fixture
def person(client: Client, db: None) -> Person:
    return Person(client)


def _register(client: Client, **metadata: Any) -> Any:
    body = {"client_name": "Claude", "redirect_uris": [CALLBACK], **metadata}
    body.setdefault("token_endpoint_auth_method", "none")
    return client.post("/oauth/register/", data=json.dumps(body), content_type="application/json")


def _authorize_query(client_id: str, challenge: str, **extra: str) -> dict[str, str]:
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": CALLBACK,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "xyz",
        "scope": "mcp",
        "resource": f"{BASE}/mcp",
    }
    return {**query, **extra}


def _consent_form(page: Any) -> dict[str, str]:
    """The hidden fields of the consent form, as the browser posts them."""
    form = page.context["form"]
    return {name: form[name].value() or "" for name in form.fields if name != "allow"}


def _mcp(client: Client, token: str | None, method: str, params: JSONObject | None = None) -> Any:
    message = {"jsonrpc": "2.0", "id": next(_ids), "method": method, "params": params or {}}
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post(
        "/mcp", data=json.dumps(message), content_type="application/json", headers=headers
    )


def _tool(client: Client, token: str, tool: str, arguments: JSONObject) -> JSONObject:
    response = _mcp(client, token, "tools/call", {"name": tool, "arguments": arguments})
    result: JSONObject = response.json()["result"]
    assert result["isError"] is False, result
    content: JSONObject = result["structuredContent"]
    return content


@pytest.mark.integration
class TestTheWholeFlow:
    def test_a_client_with_only_the_url_connects_and_acts(self, person: Person) -> None:
        client = person.client
        # 1. /mcp without a token points at the resource metadata.
        challenge_header = _mcp(client, None, "tools/list")["WWW-Authenticate"]
        metadata_url = challenge_header.split('resource_metadata="')[1].split('"')[0]
        assert metadata_url == f"{BASE}/.well-known/oauth-protected-resource/mcp"
        # 2. The resource names its authorization server, which lists its endpoints.
        resource = client.get(urlsplit(metadata_url).path).json()
        assert resource["resource"] == f"{BASE}/mcp"
        [issuer] = resource["authorization_servers"]
        server = client.get("/.well-known/oauth-authorization-server").json()
        assert server["issuer"] == issuer == BASE
        # 3. It registers itself.
        registered = client.post(
            urlsplit(server["registration_endpoint"]).path,
            data=json.dumps(
                {
                    "client_name": "Claude",
                    "redirect_uris": [CALLBACK],
                    "token_endpoint_auth_method": "none",
                }
            ),
            content_type="application/json",
        )
        assert registered.status_code == 201, registered.content
        client_id = registered.json()["client_id"]
        # 4. The person, not signed in, is sent to the normal login first.
        verifier, challenge = _pkce()
        authorize_path = urlsplit(server["authorization_endpoint"]).path
        query = urlencode(_authorize_query(client_id, challenge))
        to_login = client.get(f"{authorize_path}?{query}")
        assert to_login.status_code == 302
        assert to_login["Location"].startswith("/login/?next=/oauth/authorize/")
        client.force_login(person.user)
        # 5. Consent: the client's name, the redirect host, the workspace.
        page = client.get(f"{authorize_path}?{query}")
        assert page.status_code == 200
        html = page.content.decode()
        assert "<strong" in html and "Claude</strong> wants to access your Symban workspace" in html
        assert "client.example.com" in html and "Not verified by Symban" in html
        assert 'href="/settings/connect-ai/"' in html  # K121.1: where it is revoked
        approved = client.post(authorize_path, data={**_consent_form(page), "allow": "on"})
        assert approved.status_code == 302
        back = parse_qs(urlsplit(approved["Location"]).query)
        assert approved["Location"].startswith(CALLBACK)
        assert (back["state"], back["iss"]) == (["xyz"], [BASE])
        connection = WorkspaceToken.objects.get(kind="oauth")
        assert (connection.workspace_id, connection.created_by_id) == (
            person.workspace_id,
            person.user.pk,
        )
        # 6. The code becomes tokens with the verifier.
        token_path = urlsplit(server["token_endpoint"]).path
        tokens = client.post(
            token_path,
            data={
                "grant_type": "authorization_code",
                "code": back["code"][0],
                "redirect_uri": CALLBACK,
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": f"{BASE}/mcp",
            },
        ).json()
        access = tokens["access_token"]
        # 7. /mcp: list the tools, write as an agent.
        tools = _mcp(client, access, "tools/list").json()["result"]["tools"]
        assert "add_comment" in {tool["name"] for tool in tools}
        comment = {
            "task_id": person.task.id,
            "text": "Signed in with OAuth",
            "event_id": "evt-oauth-1",
            "as_agent": person.agent.id,
        }
        original = _tool(client, access, "add_comment", comment)
        # 8. Refresh, then replay the same event: still one comment.
        refreshed = client.post(
            token_path,
            data={
                "grant_type": "refresh_token",
                "refresh_token": tokens["refresh_token"],
                "client_id": client_id,
            },
        ).json()
        replay = _tool(client, refreshed["access_token"], "add_comment", comment)
        assert replay == original
        [stored] = Activity.objects.filter(task=person.task, kind="comment")
        assert stored.payload["credential"] == {"kind": "oauth", "id": connection.id}
        assert _mcp(client, access, "tools/list").status_code == 401
        # 9. K107.3: the person revokes the connection on the agents page.
        revoked = client.post(f"/agents/oauth-connections/{connection.id}/revoke/")
        assert revoked.status_code == 302
        after = _mcp(client, refreshed["access_token"], "tools/list")
        assert after.status_code == 401
        assert 'error="invalid_token"' in after["WWW-Authenticate"]
        dead_refresh = client.post(
            token_path,
            data={
                "grant_type": "refresh_token",
                "refresh_token": refreshed["refresh_token"],
                "client_id": client_id,
            },
        )
        assert (dead_refresh.status_code, dead_refresh.json()["error"]) == (400, "invalid_grant")

    def test_approving_the_same_client_again_keeps_one_connection(self, person: Person) -> None:
        client_id = _register(person.client).json()["client_id"]
        person.client.force_login(person.user)
        for _ in range(2):
            _, challenge = _pkce()
            path = f"/oauth/authorize/?{urlencode(_authorize_query(client_id, challenge))}"
            page = person.client.get(path)
            person.client.post("/oauth/authorize/", data={**_consent_form(page), "allow": "on"})

        assert WorkspaceToken.objects.filter(kind="oauth").count() == 1
        assert Grant.objects.count() == 2


@pytest.mark.integration
class TestDiscovery:
    def test_the_authorization_server_metadata(self, client: Client) -> None:
        response = client.get("/.well-known/oauth-authorization-server")

        assert response.json() == {
            "issuer": BASE,
            "authorization_endpoint": f"{BASE}/oauth/authorize/",
            "token_endpoint": f"{BASE}/oauth/token/",
            "revocation_endpoint": f"{BASE}/oauth/revoke/",
            "registration_endpoint": f"{BASE}/oauth/register/",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "scopes_supported": ["mcp"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "revocation_endpoint_auth_methods_supported": ["none"],
            "authorization_response_iss_parameter_supported": True,
            "client_id_metadata_document_supported": False,
        }

    @pytest.mark.parametrize(
        "path",
        ["/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"],
    )
    def test_the_protected_resource_metadata(self, client: Client, path: str) -> None:
        assert client.get(path).json() == {
            "resource": f"{BASE}/mcp",
            "authorization_servers": [BASE],
            "scopes_supported": ["mcp"],
            "bearer_methods_supported": ["header"],
            "resource_name": "Symban",
        }

    def test_everything_is_gone_while_oauth_is_off(self, client: Client, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = ""

        for path in (
            "/.well-known/oauth-authorization-server",
            "/.well-known/oauth-protected-resource/mcp",
            "/oauth/authorize/",
        ):
            assert client.get(path).status_code == 404
        assert _register(client).status_code == 404


@pytest.mark.integration
@pytest.mark.django_db
class TestRegistration:
    def test_registers_a_public_client_from_the_dcr_source(self, client: Client) -> None:
        response = _register(client)

        assert response.status_code == 201
        body = response.json()
        app = Application.objects.get(client_id=body["client_id"])
        assert (app.name, app.client_type, app.redirect_uris) == ("Claude", "public", CALLBACK)
        assert app.registration_source == "dcr"
        assert body["token_endpoint_auth_method"] == "none"

    @pytest.mark.parametrize(
        "redirect_uris", [["http://client.example.com/cb"], ["myapp://cb"], []]
    )
    def test_refuses_a_redirect_that_is_not_https_or_loopback(
        self, client: Client, redirect_uris: list[str]
    ) -> None:
        response = _register(client, redirect_uris=redirect_uris)

        assert (response.status_code, response.json()["error"]) == (400, "invalid_redirect_uri")
        assert Application.objects.count() == 0

    @pytest.mark.parametrize("glue", [" ", "\n", "\t"])
    def test_refuses_a_second_uri_smuggled_in_with_whitespace(
        self, client: Client, glue: str
    ) -> None:
        # Review of #193: the toolkit space-joins the list and splits it again.
        response = _register(
            client, redirect_uris=[f"https://good.example.com/cb{glue}http://evil.com/cb"]
        )

        assert (response.status_code, response.json()["error"]) == (400, "invalid_redirect_uri")
        assert Application.objects.count() == 0

    def test_refuses_a_registration_without_an_auth_method(self, client: Client) -> None:
        # RFC 7591 defaults it to client_secret_basic: a confidential client.
        body = {"client_name": "Claude", "redirect_uris": [CALLBACK]}

        response = client.post(
            "/oauth/register/", data=json.dumps(body), content_type="application/json"
        )

        assert (response.status_code, response.json()["error"]) == (400, "invalid_client_metadata")
        assert Application.objects.count() == 0

    def test_accepts_a_loopback_redirect(self, client: Client) -> None:
        assert _register(client, redirect_uris=["http://127.0.0.1:33418/cb"]).status_code == 201

    @pytest.mark.parametrize(
        "metadata",
        [
            pytest.param({"grant_types": ["client_credentials"]}, id="client_credentials"),
            pytest.param({"grant_types": ["authorization_code", "password"]}, id="password"),
            pytest.param({"token_endpoint_auth_method": "client_secret_basic"}, id="confidential"),
            pytest.param({"response_types": ["token"]}, id="implicit"),
        ],
    )
    def test_refuses_anything_but_a_public_code_client(
        self, client: Client, metadata: dict[str, Any]
    ) -> None:
        response = _register(client, **metadata)

        assert (response.status_code, response.json()["error"]) == (400, "invalid_client_metadata")
        assert Application.objects.count() == 0

    def test_refuses_past_the_hourly_ceiling(self, client: Client, settings: Any) -> None:
        settings.OAUTH_DCR_MAX_PER_HOUR = 2
        assert [_register(client).status_code for _ in range(2)] == [201, 201]

        response = _register(client)

        assert response.status_code == 429
        assert response["Retry-After"] == "3600"
        assert Application.objects.count() == 2

    def test_a_body_that_is_not_json_is_the_toolkit_s_error(self, client: Client) -> None:
        response = client.post("/oauth/register/", data="nope", content_type="application/json")

        assert (response.status_code, response.json()["error"]) == (400, "invalid_client_metadata")

    def test_a_client_can_read_its_registration_but_not_change_or_delete_it(
        self, client: Client
    ) -> None:
        body = _register(client).json()
        path = urlsplit(body["registration_client_uri"]).path
        auth = {"Authorization": f"Bearer {body['registration_access_token']}"}

        assert client.get(path, headers=auth).status_code == 200
        assert client.delete(path, headers=auth).status_code == 405
        assert (
            client.put(path, data="{}", content_type="application/json", headers=auth).status_code
            == 405
        )
        assert Application.objects.count() == 1


@pytest.mark.integration
class TestAuthorizationRefusals:
    """Each refusal leaves no grant and no connection."""

    @pytest.fixture
    def client_id(self, person: Person) -> str:
        client_id: str = _register(person.client).json()["client_id"]
        person.client.force_login(person.user)
        return client_id

    def _get(self, person: Person, client_id: str, **extra: str) -> Any:
        _, challenge = _pkce()
        query = {
            key: value
            for key, value in _authorize_query(client_id, challenge, **extra).items()
            if value != "-"
        }
        return person.client.get(f"/oauth/authorize/?{urlencode(query)}")

    @pytest.mark.parametrize(
        ("extra", "reason"),
        [
            pytest.param({"state": "-"}, "no state parameter", id="no-state"),
            pytest.param(
                {"redirect_uri": "http://client.example.com/callback"},
                "must be https",
                id="http-not-loopback",
            ),
            pytest.param(
                {"resource": "https://other.example.com/api"},
                "only grants access",
                id="other-resource",
            ),
        ],
    )
    def test_shows_the_reason_on_the_page_without_redirecting(
        self, person: Person, client_id: str, extra: dict[str, str], reason: str
    ) -> None:
        response = self._get(person, client_id, **extra)

        assert response.status_code == 400
        assert reason in response.content.decode()
        assert "Approve" not in response.content.decode()

    def test_a_redirect_uri_other_than_the_registered_one_is_not_followed(
        self, person: Person, client_id: str
    ) -> None:
        response = self._get(person, client_id, redirect_uri="https://evil.example.com/callback")

        assert response.status_code == 400
        assert "Location" not in response.headers

    @pytest.mark.parametrize(
        "extra",
        [
            pytest.param({"code_challenge": "-", "code_challenge_method": "-"}, id="no-pkce"),
            pytest.param({"code_challenge_method": "plain"}, id="plain"),
        ],
    )
    def test_a_request_without_s256_pkce_is_refused(
        self, person: Person, client_id: str, extra: dict[str, str]
    ) -> None:
        response = self._get(person, client_id, **extra)

        assert response.status_code == 400
        assert "PKCE with code_challenge_method=S256" in response.content.decode()
        assert "Location" not in response.headers

    def test_deny_sends_access_denied_with_state_and_iss(
        self, person: Person, client_id: str
    ) -> None:
        page = self._get(person, client_id)

        denied = person.client.post("/oauth/authorize/", data=_consent_form(page))

        back = parse_qs(urlsplit(denied["Location"]).query)
        assert denied["Location"].startswith(CALLBACK)
        assert (back["error"], back["state"], back["iss"]) == (["access_denied"], ["xyz"], [BASE])
        assert WorkspaceToken.objects.filter(kind="oauth").count() == 0

    def test_a_tampered_hidden_state_is_refused_on_post(
        self, person: Person, client_id: str
    ) -> None:
        page = self._get(person, client_id)

        response = person.client.post(
            "/oauth/authorize/", data={**_consent_form(page), "state": "", "allow": "on"}
        )

        assert response.status_code == 400
        assert WorkspaceToken.objects.filter(kind="oauth").count() == 0
        assert Grant.objects.count() == 0

    @pytest.mark.parametrize(
        "tamper",
        [
            pytest.param({"scope": "admin"}, id="scope"),
            pytest.param({"client_id": "no-such-client"}, id="unknown-client"),
            pytest.param({"redirect_uri": "https://client.example.com/other"}, id="redirect"),
        ],
    )
    def test_a_tampered_approval_creates_no_connection(
        self, person: Person, client_id: str, tamper: dict[str, str]
    ) -> None:
        # Review of #193: the connection is written only once the toolkit
        # has validated the request it approves.
        page = self._get(person, client_id)

        response = person.client.post(
            "/oauth/authorize/", data={**_consent_form(page), **tamper, "allow": "on"}
        )

        assert response.status_code in {302, 400}
        if response.status_code == 302:
            assert "code=" not in response["Location"]
        assert WorkspaceToken.objects.filter(kind="oauth").count() == 0
        assert Grant.objects.count() == 0
        assert not WebhookDelivery.objects.filter(event="workspace_token.issued").exists()

    def test_a_code_in_the_registered_redirect_does_not_count_as_issued(
        self, person: Person
    ) -> None:
        # Re-review of #193: a redirect URI registered with "?code=..." made
        # an error redirect look like an approval to a query-string check.
        callback = f"{CALLBACK}?code=fake"
        client_id = _register(person.client, redirect_uris=[callback]).json()["client_id"]
        person.client.force_login(person.user)
        page = self._get(person, client_id, redirect_uri=callback)
        assert page.status_code == 200

        response = person.client.post(
            "/oauth/authorize/", data={**_consent_form(page), "scope": "admin", "allow": "on"}
        )

        assert response.status_code in {302, 400}
        assert WorkspaceToken.objects.filter(kind="oauth").count() == 0
        assert not WebhookDelivery.objects.filter(event="workspace_token.issued").exists()

    def test_the_consent_screen_shows_even_when_the_client_asks_to_skip_it(
        self, person: Person, client_id: str
    ) -> None:
        # Review of #193: approval_prompt=auto skipped consent for a client
        # that already holds a live token (Design 4/5: always shown).
        page = self._get(person, client_id)
        person.client.post("/oauth/authorize/", data={**_consent_form(page), "allow": "on"})
        access_token(WorkspaceToken.objects.get(kind="oauth"))  # a live token for this client

        again = self._get(person, client_id, approval_prompt="auto")

        assert again.status_code == 302
        assert "approval_prompt" not in again["Location"] and "code=" not in again["Location"]
        again = person.client.get(again["Location"])
        assert again.status_code == 200
        assert "Approve" in again.content.decode()

    def test_post_without_csrf_is_forbidden(self, person: Person, client_id: str) -> None:
        page = self._get(person, client_id)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(person.user)

        response = strict.post("/oauth/authorize/", data={**_consent_form(page), "allow": "on"})

        assert response.status_code == 403
        assert WorkspaceToken.objects.filter(kind="oauth").count() == 0

    def test_an_unsafe_client_name_is_not_shown(self, person: Person) -> None:
        # The name comes from an anonymous registration: a right-to-left
        # override could fake another name, so the screen falls back.
        client_id = _register(person.client, client_name="Cla\u202eude").json()["client_id"]
        person.client.force_login(person.user)

        html = self._get(person, client_id).content.decode()

        assert "OAuth client</strong> wants to access" in html
        assert "\u202e" not in html

    def test_the_consent_screen_cannot_be_framed(self, person: Person, client_id: str) -> None:
        response = self._get(person, client_id)

        assert response.status_code == 200
        assert response["X-Frame-Options"] == "DENY"
        assert response["Content-Security-Policy"] == "frame-ancestors 'none'"

    def test_a_wrong_code_verifier_gets_no_token(self, person: Person, client_id: str) -> None:
        page = self._get(person, client_id)
        approved = person.client.post(
            "/oauth/authorize/", data={**_consent_form(page), "allow": "on"}
        )
        code = parse_qs(urlsplit(approved["Location"]).query)["code"][0]

        response = person.client.post(
            "/oauth/token/",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CALLBACK,
                "client_id": client_id,
                "code_verifier": _pkce()[0],
            },
        )

        assert (response.status_code, response.json()["error"]) == (400, "invalid_grant")
        assert AccessToken.objects.filter(user=person.user).count() == 0

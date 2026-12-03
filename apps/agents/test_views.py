import io
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.signals import got_request_exception
from django.db import DatabaseError
from django.db.backends.utils import CursorWrapper
from django.http import HttpRequest
from django.test import Client, override_settings
from django.views.debug import ExceptionReporter
from django_q.conf import Conf
from PIL import Image

from apps.agents._archive_helpers import World
from apps.agents.domain.actors import Actor
from apps.agents.domain.entities import AgentColor
from apps.agents.domain.exceptions import InvalidToken
from apps.agents.factories import AgentFactory
from apps.agents.gateways import agent_gateway
from apps.agents.models import Agent, WorkspaceToken
from apps.agents.usecases import (
    authenticate_token,
    generate_agent_token,
    issue_workspace_token,
    list_agent_cards,
    list_agents,
    list_workspace_tokens,
    set_agent_webhook,
)
from apps.boards.factories import BoardFactory
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.factories import WorkspaceWebhookFactory
from apps.dispatches.gateways import delivery_gateway, workspace_webhook_gateway
from apps.dispatches.models import WebhookDelivery, WorkspaceWebhook
from apps.dispatches.usecases import dispatch_to_agent, list_deliveries
from apps.oauth.factories import ApplicationFactory, oauth_connection
from apps.playbooks.usecases import update_agent_role
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person
from core._style_helpers import raw_agent_color_styles

if TYPE_CHECKING:
    from django.db.backends.utils import _ExecuteParameters
    from django.test.client import _MonkeyPatchedWSGIResponse

MASK = "••••••••••••"


@pytest.fixture
def person(db: None) -> User:
    # With a board: an agent needs one (K57.1).
    return MembershipFactory.create(workspace=BoardFactory.create().workspace).user


def workspace_id_of(user: User) -> int:
    return user.membership.workspace_id


def agents_page(client: Client) -> str:
    """The board's Agents in its settings (K409.2), where /agents/ goes: the
    person's one board, which the workspace's agents share."""
    response = client.get("/agents/", follow=True)
    assert response.status_code == 200
    return response.content.decode()


def agent_page(client: Client, agent: Agent) -> str:
    """An agent's page (K409.2, in place of its modal)."""
    response = client.get(f"/b/{agent.board_id}/settings/agents/{agent.id}/")
    assert response.status_code == 200
    return response.content.decode()


@dataclass(eq=False)
class _Node:
    tag: str
    attrs: dict[str, str]
    parent: "_Node | None"
    text: str = ""

    def closest(self, tag: str) -> "_Node | None":
        node = self.parent
        while node is not None and node.tag != tag:
            node = node.parent
        return node


class _Outline(HTMLParser):
    """Element tree of a page, enough to assert where forms and buttons sit."""

    VOID = frozenset({"input", "meta", "link", "br", "img", "hr"})

    def __init__(self) -> None:
        super().__init__()
        self.nodes: list[_Node] = []
        self._open: list[_Node] = []

    @classmethod
    def of(cls, html: str) -> "_Outline":
        outline = cls()
        outline.feed(html)
        return outline

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _Node(tag, {k: v or "" for k, v in attrs}, self._open[-1] if self._open else None)
        self.nodes.append(node)
        if tag not in self.VOID:
            self._open.append(node)

    def handle_endtag(self, tag: str) -> None:
        while self._open and self._open.pop().tag != tag:
            pass

    def handle_data(self, data: str) -> None:
        for node in self._open:
            node.text += data

    def forms_posting_to(self, action: str) -> list[_Node]:
        return [n for n in self.nodes if n.tag == "form" and n.attrs.get("action") == action]

    def buttons_labelled(self, label: str) -> list[_Node]:
        return [n for n in self.nodes if n.tag == "button" and n.text.strip() == label]

    def by_id(self, node_id: str) -> _Node:
        (target,) = [n for n in self.nodes if n.attrs.get("id") == node_id]
        return target

    def _text_of_id(self, node_id: str) -> str:
        return self.by_id(node_id).text.strip()

    def label_of(self, node: _Node) -> str:
        return self._text_of_id(node.attrs["aria-labelledby"])

    def description_of(self, node: _Node) -> str:
        return self._text_of_id(node.attrs["aria-describedby"])


def _input_with_id_prefix(html: str, prefix: str) -> _Node:
    (field,) = [
        n
        for n in _Outline.of(html).nodes
        if n.tag == "input" and n.attrs.get("id", "").startswith(prefix)
    ]
    return field


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentsPage:
    def test_lists_the_workspace_agents_with_their_token_prefix(
        self, client: Client, person: User
    ) -> None:
        workspace_id = workspace_id_of(person)
        coder = AgentFactory.create(workspace_id=workspace_id, name="Code Agent")
        AgentFactory.create(workspace_id=workspace_id, name="Idle Agent")
        AgentFactory.create(name="Their Agent")
        raw = generate_agent_token.execute(workspace_id, coder.id)
        client.force_login(person)

        html = agents_page(client) + agent_page(client, coder)

        assert "Code Agent" in html
        assert f"{raw[:10]}…" in html
        assert raw not in html
        assert "Idle Agent" in html
        assert "No token" not in html  # K64: nothing about tokens
        assert "Their Agent" not in html
        # K31.4: agents may create agents through MCP; tokens stay UI-only
        # (said in Connect AI's "Technical details" since K121.2).
        connect = client.post("/agents/workspace-tokens/", {"label": ""}).content.decode()
        assert "Only people manage access keys" in connect
        assert "cannot create agents" not in connect

    def test_says_every_mcp_write_names_its_agent(self, client: Client, person: User) -> None:
        # K31.2: any token of the workspace writes as the agent its call
        # names (as_agent); a workspace token is no longer whoami-only.
        client.force_login(person)

        html = client.post("/agents/workspace-tokens/", {"label": ""}).content.decode()

        assert "only call" not in html
        assert "Every change names the agent it acts as in <code>as_agent</code>" in html

    def test_offers_the_eight_palette_colors(self, client: Client, person: User) -> None:
        client.force_login(person)

        html = agents_page(client)

        for color in AgentColor:
            assert f'name="color" value="{color}"' in html

    @pytest.mark.parametrize("color", list(AgentColor))
    def test_paints_agent_and_swatch_colors_through_their_token(
        self, client: Client, person: User, color: AgentColor
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person), color=color.value)
        client.force_login(person)

        listed = raw_agent_color_styles(agents_page(client), color.value)
        page = raw_agent_color_styles(agent_page(client, agent), color.value)

        # K409.2: the agent's avatar on its row and the swatch in "New
        # agent"; on its page its avatar, its 72 px Image preview (K219.2)
        # and its swatch.
        assert (len(listed[0]), len(page[0])) == (2, 3)
        assert listed[1] == page[1] == []


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("fake_dns")
class TestNoWebhooksOrAgentTokensOnThePage:
    """K64: MCP connects through workspace tokens only, and webhooks are
    hidden from the app. The backend keeps both (K72 decides webhooks); an
    agent's token that still exists is shown only to be revoked."""

    def test_shows_no_webhook_even_when_one_is_configured(
        self, client: Client, person: User
    ) -> None:
        workspace_id = workspace_id_of(person)
        agent = AgentFactory.create(workspace_id=workspace_id, name="Hooked")
        set_agent_webhook.execute(workspace_id, agent.id, HOOK, BEARER)
        dispatch_to_agent.execute(agent.id, DispatchEvent.TEST, None)
        WorkspaceWebhookFactory.create(workspace_id=workspace_id, manager_agent=agent)
        client.force_login(person)

        html = agents_page(client) + agent_page(client, agent)

        assert "Hooked" in html
        # K121.4: the manager's disabled Archive says why, and its row has
        # the "Notifications" badge, in the words the Design approved
        # (prototype B v3); nothing names a webhook.
        note = (
            "Handles the workspace notifications. Choose another agent for that before archiving."
        )
        assert html.count(note) == 1
        assert "webhook" not in html.lower()
        for gone in ("whsec_", "Send test", "Rotate secret", "Last delivery", "Authorization"):
            assert gone not in html
        assert [
            form.attrs["action"]
            for form in _Outline.of(html).nodes
            if form.tag == "form" and "webhook" in form.attrs.get("action", "")
        ] == []

    def test_offers_no_way_to_get_an_agent_token(self, client: Client, person: User) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person), name="Plain")
        client.force_login(person)

        html = agents_page(client) + agent_page(client, agent)

        assert "Plain" in html
        for gone in ("Generate token", "Regenerate", "No token", "Old key"):
            assert gone not in html
        assert _Outline.of(html).forms_posting_to(f"/agents/{agent.id}/token/") == []

    def test_an_existing_agent_token_is_legacy_and_can_only_be_revoked(
        self, client: Client, person: User
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person), name="Old")
        raw = generate_agent_token.execute(workspace_id_of(person), agent.id)
        client.force_login(person)

        html = agent_page(client, agent)

        page = _Outline.of(html)
        (line,) = [n for n in page.nodes if n.tag == "p" and n.attrs.get("data-old-key") == ""]
        assert " ".join(line.text.split()) == f"Old key {raw[:10]}… · never used"
        assert raw not in html + agents_page(client)
        (revoke,) = page.buttons_labelled("Revoke old key")
        assert revoke.attrs["commandfor"] == f"confirm-revoke-{agent.id}"
        assert len(page.forms_posting_to(f"/agents/{agent.id}/token/revoke/")) == 1
        assert page.forms_posting_to(f"/agents/{agent.id}/token/") == []
        assert "Regenerate" not in html

    def test_the_legacy_line_says_when_the_token_was_last_used(
        self, client: Client, person: User
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        raw = generate_agent_token.execute(workspace_id_of(person), agent.id)
        authenticate_token.execute(raw)
        client.force_login(person)

        page = _Outline.of(agent_page(client, agent))

        (line,) = [n for n in page.nodes if n.tag == "p" and n.attrs.get("data-old-key") == ""]
        assert " ".join(line.text.split()) == f"Old key {raw[:10]}… · last used 0 minutes ago"

    def test_the_legacy_token_still_reaches_mcp(self, client: Client, person: User) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        raw = generate_agent_token.execute(workspace_id_of(person), agent.id)
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}

        response = client.post(
            "/mcp",
            data=ping,
            content_type="application/json",
            headers={"Authorization": f"Bearer {raw}"},
        )

        assert response.status_code == 200
        assert response.json() == {"jsonrpc": "2.0", "id": 1, "result": {}}

    def test_says_what_an_agent_is_without_naming_as_agent(
        self, client: Client, person: User
    ) -> None:
        # K121.4: the prototype's lead replaces the as_agent explanation;
        # K409.2 says it of the board.
        client.force_login(person)

        html = agents_page(client)

        assert "as_agent" not in html
        board = person.membership.workspace.boards.get()
        assert (
            f"The names your AI works under on {board.name}. When your AI moves a "
            "card or leaves a comment, it shows up as one of them."
        ) in html


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateAgent:
    """A board's New agent (K121.4; in its settings since K409.2), through
    the use case of the MCP create_agent tool."""

    def _agents_url(self, person: User) -> str:
        return f"/b/{person.membership.workspace.boards.get().id}/settings/agents/"

    def test_creates_the_agent_without_a_token(self, client: Client, person: User) -> None:
        # K64 (approval #31): MCP connects through workspace tokens; a new
        # agent gets no agent token at all.
        client.force_login(person)

        response = client.post(
            self._agents_url(person), {"name": " SDR  Agent ", "color": AgentColor.PINK.value}
        )

        (agent,) = list_agents.execute(workspace_id_of(person), within=None)
        assert (agent.name, agent.color) == ("SDR Agent", "pink")
        (card,) = list_agent_cards.execute(workspace_id_of(person))
        assert card.token_prefix is None
        # K409.2: on to the agent's page, which says it was created.
        assert response.status_code == 302
        html = client.get(response["Location"]).content.decode()
        assert "SDR Agent created." in html
        assert "Connect this agent now" not in html
        assert "Bearer sym_" not in html
        assert "Old key" not in html

    @pytest.mark.parametrize(
        ("data", "message"),
        [
            ({"name": "  ", "color": "indigo"}, "Agent name is required."),
            ({"name": "Coder", "color": "#ff0000"}, "Pick one of the agent colors."),
            ({"name": "coder", "color": "indigo"}, "already exists"),
        ],
    )
    def test_rejects_invalid_input_and_keeps_what_was_typed(
        self, client: Client, person: User, data: dict[str, str], message: str
    ) -> None:
        AgentFactory.create(workspace_id=workspace_id_of(person), name="Coder")
        client.force_login(person)

        response = client.post(self._agents_url(person), data)

        assert response.status_code == 422
        html = response.content.decode()
        assert "Connect this agent now" not in html
        assert [a.name for a in list_agents.execute(workspace_id_of(person), within=None)] == [
            "Coder"
        ]
        # K409.2: "New agent" comes back open, with the error on its name
        # field and what was typed.
        outline = _Outline.of(html)
        details = outline.by_id("new-agent")
        assert "open" in details.attrs
        name = outline.by_id("new-agent-name")
        assert name.closest("details") is details
        assert (name.attrs["value"], name.attrs["aria-invalid"]) == (data["name"], "true")
        assert message in outline.description_of(name)


@pytest.mark.integration
@pytest.mark.django_db
class TestTokens:
    def test_a_regenerate_post_does_not_replace_the_token(
        self, client: Client, person: User
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        old = generate_agent_token.execute(workspace_id_of(person), agent.id)
        client.force_login(person)

        response = client.post(f"/agents/{agent.id}/token/")

        assert authenticate_token.execute(old).agent_id == agent.id
        (card,) = list_agent_cards.execute(workspace_id_of(person))
        assert card.token_prefix == old[:10]
        assert response.status_code == 404
        assert client.get(f"/agents/{agent.id}/token/").status_code == 404

    def test_revoking_kills_the_token_and_goes_back_to_the_agent(
        self, client: Client, person: User
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        raw = generate_agent_token.execute(workspace_id_of(person), agent.id)
        client.force_login(person)

        response = client.post(f"/agents/{agent.id}/token/revoke/", follow=True)

        # K409.2: back on the agent's page.
        assert response.redirect_chain == [
            (f"/b/{agent.board_id}/settings/agents/{agent.id}/", 302)
        ]
        with pytest.raises(InvalidToken):
            authenticate_token.execute(raw)
        assert "Old key" not in response.content.decode()

    @pytest.mark.parametrize("path", ["/agents/{id}/token/", "/agents/{id}/token/revoke/"])
    def test_another_workspace_agent_is_404(self, client: Client, person: User, path: str) -> None:
        theirs = AgentFactory.create()
        raw = generate_agent_token.execute(theirs.workspace_id, theirs.id)
        client.force_login(person)

        assert client.post(path.format(id=theirs.id)).status_code == 404
        assert authenticate_token.execute(raw).agent_id == theirs.id

    @pytest.mark.parametrize(("path", "label"), [("/agents/{id}/token/revoke/", "Revoke old key")])
    def test_token_actions_only_post_from_a_confirmation_alertdialog(
        self, client: Client, person: User, path: str, label: str
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        generate_agent_token.execute(workspace_id_of(person), agent.id)
        client.force_login(person)

        page = _Outline.of(agent_page(client, agent))

        (action_form,) = page.forms_posting_to(path.format(id=agent.id))
        dialog = action_form.closest("dialog")
        assert dialog is not None, "the POST form must live inside the confirmation dialog"
        assert dialog.attrs["role"] == "alertdialog"
        assert page.label_of(dialog) and page.description_of(dialog)
        (opener,) = page.buttons_labelled(label)
        assert opener.closest("form") is None, "the card button must not submit by itself"
        assert opener.attrs["type"] == "button"
        assert (opener.attrs["commandfor"], opener.attrs["command"]) == (
            dialog.attrs["id"],
            "show-modal",
        )
        (cancel,) = [b for b in page.buttons_labelled("Cancel") if b.closest("dialog") is dialog]
        cancel_form = cancel.closest("form")
        assert cancel_form is not None and cancel_form.attrs["method"] == "dialog"


SECRET = re.compile(r"whsec_[\w-]{40,}")
HOOK = "https://agent.example.com/hooks/kanban"


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("fake_dns")
class TestWebhook:
    def test_saving_a_first_url_stores_it_and_a_secret_without_showing_them(
        self, client: Client, person: User
    ) -> None:
        # K64: webhooks are hidden from the app; the view stays until K72.
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        client.force_login(person)

        response = client.post(f"/agents/{agent.id}/webhook/", {"webhook_url": HOOK})

        assert response.status_code == 200
        assert "no-store" in response["Cache-Control"]
        assert SECRET.search(response.content.decode()) is None
        (card,) = list_agent_cards.execute(workspace_id_of(person))
        assert card.webhook_url == HOOK and card.webhook_secret_prefix is not None
        assert HOOK not in agents_page(client)

    def test_never_shows_a_stored_authorization(self, client: Client, person: User) -> None:
        # Write-only (#118): no page of the agents screen renders it back,
        # not even after the URL is saved again from the form.
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        bearer = "Bearer grok-" + "t" * 32  # pragma: allowlist secret
        set_agent_webhook.execute(agent.workspace_id, agent.id, HOOK, bearer)
        client.force_login(person)

        saved = client.post(f"/agents/{agent.id}/webhook/", {"webhook_url": HOOK}, follow=True)
        listed = client.get("/agents/", follow=True)

        assert saved.status_code == listed.status_code == 200
        assert HOOK not in listed.content.decode()
        for page in (saved, listed):
            assert "grok-" not in page.content.decode()
        (card,) = list_agent_cards.execute(agent.workspace_id)
        assert "grok-" not in repr(card)

    def test_changing_the_url_confirms_it_was_saved_and_keeps_the_secret(
        self, client: Client, person: User
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        secret = set_agent_webhook.execute(workspace_id_of(person), agent.id, HOOK)
        assert secret is not None
        client.force_login(person)

        response = client.post(
            f"/agents/{agent.id}/webhook/", {"webhook_url": "https://other.example/h"}, follow=True
        )

        # Back on the agent's board tab (K57.3).
        assert response.redirect_chain == [
            (f"/b/{agent.board_id}/settings/agents/{agent.id}/", 302)
        ]
        html = response.content.decode()
        assert f"Webhook URL of {agent.name} saved. Its signing secret is unchanged." in html
        assert secret not in html
        (card,) = list_agent_cards.execute(workspace_id_of(person))
        assert (card.webhook_url, card.webhook_secret_prefix) == (
            "https://other.example/h",
            secret[:12],
        )

    def test_clearing_the_url_confirms_the_webhook_was_removed(
        self, client: Client, person: User
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        set_agent_webhook.execute(workspace_id_of(person), agent.id, HOOK)
        client.force_login(person)

        response = client.post(f"/agents/{agent.id}/webhook/", {"webhook_url": ""}, follow=True)

        assert f"Webhook of {agent.name} removed." in response.content.decode()
        (card,) = list_agent_cards.execute(workspace_id_of(person))
        assert card.webhook_url == ""

    @pytest.mark.parametrize(
        "url", ["http://127.0.0.1:8765/", "http://localhost/", "http://169.254.169.254/latest"]
    )
    def test_refuses_a_local_url(self, client: Client, person: User, url: str) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        client.force_login(person)

        response = client.post(f"/agents/{agent.id}/webhook/", {"webhook_url": url})

        assert response.status_code == 422
        (card,) = list_agent_cards.execute(workspace_id_of(person))
        assert card.webhook_url == ""

    def test_rejects_an_invalid_url(self, client: Client, person: User) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        client.force_login(person)

        response = client.post(f"/agents/{agent.id}/webhook/", {"webhook_url": "ftp://x.example"})

        assert response.status_code == 422
        (card,) = list_agent_cards.execute(workspace_id_of(person))
        assert card.webhook_url == ""

    def test_rotating_replaces_the_secret_without_showing_it(
        self, client: Client, person: User
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        old = set_agent_webhook.execute(workspace_id_of(person), agent.id, HOOK)
        assert old is not None
        client.force_login(person)

        response = client.post(f"/agents/{agent.id}/webhook/secret/")

        assert response.status_code == 200
        assert SECRET.search(response.content.decode()) is None
        (card,) = list_agent_cards.execute(workspace_id_of(person))
        assert card.webhook_secret_prefix not in (None, old[:12])

    @pytest.mark.parametrize("path", ["/agents/{id}/webhook/", "/agents/{id}/webhook/secret/"])
    def test_another_workspace_agent_is_404(self, client: Client, person: User, path: str) -> None:
        theirs = AgentFactory.create()
        client.force_login(person)

        assert client.post(path.format(id=theirs.id), {"webhook_url": HOOK}).status_code == 404
        (card,) = list_agent_cards.execute(theirs.workspace_id)
        assert (card.webhook_url, card.webhook_secret_prefix) == ("", None)

    @pytest.mark.parametrize("path", ["/agents/{id}/webhook/", "/agents/{id}/webhook/secret/"])
    def test_refuses_get(self, client: Client, person: User, path: str) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        client.force_login(person)

        assert client.get(path.format(id=agent.id)).status_code == 405


BEARER = "Bearer grok-" + "t" * 32  # pragma: allowlist secret


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("fake_dns")
class TestWebhookAuthorization:
    """The optional Authorization header (#118) saved from the agent's card:
    write-only, so the field always renders empty and blank means remove."""

    def _save(self, client: Client, agent: Agent, url: str, authorization: str) -> str:
        data = {"webhook_url": url, "webhook_authorization": authorization}
        return client.post(f"/agents/{agent.id}/webhook/", data, follow=True).content.decode()

    def _stored(self, agent: Agent) -> str:
        agent.refresh_from_db()
        return agent.webhook_authorization

    def test_saving_a_value_stores_it_and_confirms_without_showing_it(
        self, client: Client, person: User
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        set_agent_webhook.execute(agent.workspace_id, agent.id, HOOK)
        client.force_login(person)

        html = self._save(client, agent, HOOK, f"  {BEARER} ")

        assert self._stored(agent) == BEARER
        assert f"Authorization saved for {agent.name}." in html
        assert "grok-" not in html

    def test_saving_a_value_with_a_first_url_confirms_it_without_the_secret(
        self, client: Client, person: User
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        client.force_login(person)

        html = self._save(client, agent, HOOK, BEARER)

        assert SECRET.search(html) is None
        assert f"Authorization saved for {agent.name}." in html
        assert self._stored(agent) == BEARER
        assert "grok-" not in html

    def test_a_new_value_replaces_the_saved_one(self, client: Client, person: User) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        set_agent_webhook.execute(agent.workspace_id, agent.id, HOOK, "Bearer old")
        client.force_login(person)

        html = self._save(client, agent, HOOK, "Bearer new")

        assert self._stored(agent) == "Bearer new"
        assert f"Authorization saved for {agent.name}." in html

    def test_saving_blank_removes_the_saved_value(self, client: Client, person: User) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        set_agent_webhook.execute(agent.workspace_id, agent.id, HOOK, BEARER)
        client.force_login(person)

        html = self._save(client, agent, HOOK, "")

        assert self._stored(agent) == ""
        assert f"Authorization removed for {agent.name}." in html

    def test_saving_blank_with_nothing_saved_says_nothing_about_it(
        self, client: Client, person: User
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        set_agent_webhook.execute(agent.workspace_id, agent.id, HOOK)
        client.force_login(person)

        html = self._save(client, agent, HOOK, "")

        assert self._stored(agent) == ""
        assert f"Webhook URL of {agent.name} saved. Its signing secret is unchanged." in html
        assert "Authorization saved" not in html
        assert "Authorization removed" not in html

    def test_a_post_without_the_field_keeps_the_saved_value(
        self, client: Client, person: User
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        set_agent_webhook.execute(agent.workspace_id, agent.id, HOOK, BEARER)
        client.force_login(person)

        response = client.post(
            f"/agents/{agent.id}/webhook/", {"webhook_url": "https://other.example/h"}, follow=True
        )

        assert self._stored(agent) == BEARER
        assert "Authorization removed" not in response.content.decode()

    def test_removing_the_url_removes_it_and_says_so(self, client: Client, person: User) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        set_agent_webhook.execute(agent.workspace_id, agent.id, HOOK, BEARER)
        client.force_login(person)

        html = self._save(client, agent, "", "")

        assert self._stored(agent) == ""
        assert f"Webhook of {agent.name} removed, with its Authorization." in html

    def test_an_invalid_value_is_refused_without_echoing_it(
        self, client: Client, person: User
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        set_agent_webhook.execute(agent.workspace_id, agent.id, HOOK, "Bearer old")
        client.force_login(person)

        response = client.post(
            f"/agents/{agent.id}/webhook/",
            {"webhook_url": HOOK, "webhook_authorization": "Bearer grok-a\r\nX-Evil: 1"},
        )

        assert response.status_code == 422
        html = response.content.decode()
        assert "grok-" not in html and "X-Evil" not in html
        assert self._stored(agent) == "Bearer old"

    def test_the_saved_confirmation_is_a_status(self, client: Client, person: User) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        set_agent_webhook.execute(agent.workspace_id, agent.id, HOOK)
        client.force_login(person)

        html = self._save(client, agent, HOOK, BEARER)

        message = f"Authorization saved for {agent.name}."
        roles = [n.attrs.get("role") for n in _Outline.of(html).nodes if n.text.strip() == message]
        assert roles == ["status"]


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("fake_dns")
class TestLastDeliveryAndSendTest:
    def test_send_test_queues_a_test_dispatch_without_showing_it(
        self, client: Client, person: User, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Dev settings deliver inline; queue instead, so nothing is POSTed.
        monkeypatch.setattr(Conf, "SYNC", False)
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        set_agent_webhook.execute(workspace_id_of(person), agent.id, HOOK)
        client.force_login(person)

        response = client.post(f"/agents/{agent.id}/webhook/test/", follow=True)

        # Back on the agent's board tab (K57.3).
        assert response.redirect_chain == [
            (f"/b/{agent.board_id}/settings/agents/{agent.id}/", 302)
        ]
        (delivery,) = list_deliveries.execute(agent.id)
        assert (delivery.event, delivery.status) == ("test", "pending")
        html = response.content.decode()
        assert "Test webhook queued." in html
        assert "Last delivery" not in html

    def test_send_test_without_a_url_explains_why(self, client: Client, person: User) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        client.force_login(person)

        response = client.post(f"/agents/{agent.id}/webhook/test/", follow=True)

        assert "Save a webhook URL for this agent first." in response.content.decode()
        assert list_deliveries.execute(agent.id) == []

    def test_send_test_for_another_workspace_agent_is_404(
        self, client: Client, person: User
    ) -> None:
        theirs = AgentFactory.create(webhook_url=HOOK, webhook_secret="whsec_x")
        client.force_login(person)

        assert client.post(f"/agents/{theirs.id}/webhook/test/").status_code == 404
        assert list_deliveries.execute(theirs.id) == []

    def test_hides_a_failed_last_delivery(self, client: Client, person: User) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        set_agent_webhook.execute(workspace_id_of(person), agent.id, HOOK)
        dispatch_id = dispatch_to_agent.execute(agent.id, DispatchEvent.TEST, None)
        row = delivery_gateway.find(dispatch_id)
        assert row is not None
        delivery_gateway.claim_attempt(row.pk, 0)
        delivery_gateway.mark_failed(row.pk, 1, 410, "HTTP 410: the agent refused the webhook.")
        client.force_login(person)

        html = agents_page(client)

        assert "the agent refused the webhook" not in html


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("fake_dns")
class TestFlashMessagesAreAnnounced:
    """The Send test result arrives after a redirect, so screen readers only
    hear it from a live region (role=status, or role=alert for errors)."""

    def _roles_of(self, html: str, message: str) -> list[str]:
        nodes = _Outline.of(html).nodes
        return [n.attrs["role"] for n in nodes if n.text.strip() == message and "role" in n.attrs]

    def test_success_is_a_status(
        self, client: Client, person: User, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(Conf, "SYNC", False)
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        set_agent_webhook.execute(workspace_id_of(person), agent.id, HOOK)
        client.force_login(person)

        html = client.post(f"/agents/{agent.id}/webhook/test/", follow=True).content.decode()

        assert self._roles_of(html, "Test webhook queued.") == ["status"]

    def test_error_is_an_alert(self, client: Client, person: User) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        client.force_login(person)

        html = client.post(f"/agents/{agent.id}/webhook/test/", follow=True).content.decode()

        assert self._roles_of(html, "Save a webhook URL for this agent first.") == ["alert"]


# A credential an invalid post must never echo, on the page or in an error
# report (PR #121 review: a NUL made the form invalid and the KeyError's
# DEBUG traceback showed the posted value).
LEAKY = "Bearer nul-" + "k" * 32  # pragma: allowlist secret


@pytest.mark.usefixtures("fake_dns")
class TestWebhookInvalidInput:
    @pytest.fixture
    def agent(self, person: User) -> Agent:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        set_agent_webhook.execute(agent.workspace_id, agent.id, HOOK, "Bearer kept")
        return agent

    @staticmethod
    def _post(
        person: User, agent: Agent, data: dict[str, str], hx: bool
    ) -> "_MonkeyPatchedWSGIResponse":
        # Not raising: a crash must show up as a status, like it does in a browser.
        client = Client(raise_request_exception=False)
        client.force_login(person)
        headers = {"HX-Request": "true"} if hx else {}
        return client.post(f"/agents/{agent.id}/webhook/", data, headers=headers)

    @pytest.mark.parametrize("hx", [False, True])
    @pytest.mark.parametrize("debug", [True, False])
    def test_a_nul_in_the_authorization_is_refused_without_echoing_it(
        self, person: User, agent: Agent, debug: bool, hx: bool
    ) -> None:
        data = {"webhook_url": HOOK, "webhook_authorization": LEAKY + "\x00"}
        with override_settings(DEBUG=debug):
            response = self._post(person, agent, data, hx)

        assert response.status_code == 422
        html = response.content.decode()
        assert "nul-kkkk" not in html
        stored = Agent.objects.get(id=agent.id)
        assert (stored.webhook_url, stored.webhook_authorization) == (HOOK, "Bearer kept")

    @pytest.mark.parametrize("hx", [False, True])
    @pytest.mark.parametrize("debug", [True, False])
    def test_a_nul_in_the_url_is_refused_without_echoing_either_field(
        self, person: User, agent: Agent, debug: bool, hx: bool
    ) -> None:
        data = {"webhook_url": HOOK + "/x\x00", "webhook_authorization": LEAKY}
        with override_settings(DEBUG=debug):
            response = self._post(person, agent, data, hx)

        assert response.status_code == 422
        html = response.content.decode()
        assert "nul-kkkk" not in html
        assert "/x\x00" not in html
        stored = Agent.objects.get(id=agent.id)
        assert (stored.webhook_url, stored.webhook_authorization) == (HOOK, "Bearer kept")

    @pytest.mark.parametrize("hx", [False, True])
    @pytest.mark.parametrize("debug", [True, False])
    @pytest.mark.parametrize(
        "url", ["https://[", "http://[::1/h", "https://a\N{FULLWIDTH NUMBER SIGN}b.example/"]
    )
    def test_a_url_that_cannot_be_parsed_is_refused_without_echoing_the_authorization(
        self, person: User, agent: Agent, url: str, debug: bool, hx: bool
    ) -> None:
        # urlsplit raised ValueError: a 500 whose DEBUG page showed the post.
        data = {"webhook_url": url, "webhook_authorization": LEAKY}
        with override_settings(DEBUG=debug):
            response = self._post(person, agent, data, hx)

        assert response.status_code == 422
        html = response.content.decode()
        assert "nul-kkkk" not in html
        stored = Agent.objects.get(id=agent.id)
        assert (stored.webhook_url, stored.webhook_authorization) == (HOOK, "Bearer kept")

    @staticmethod
    def _fail_finding_the_agent(monkeypatch: pytest.MonkeyPatch) -> None:
        def database_down(agent_id: int) -> None:
            raise DatabaseError("connection lost")

        monkeypatch.setattr(agent_gateway, "find_agent", database_down)

    @staticmethod
    def _fail_locking_the_agent(monkeypatch: pytest.MonkeyPatch) -> None:
        # After set_agent_webhook has normalized the value into its locals.
        def database_down(workspace_id: int, agent_id: int) -> None:
            raise DatabaseError("connection lost")

        monkeypatch.setattr(agent_gateway, "lock_agent", database_down)

    @staticmethod
    def _fail_storing_the_authorization(monkeypatch: pytest.MonkeyPatch) -> None:
        # Deepest point: the gateway's argument and the SQL params hold it.
        real_execute = CursorWrapper.execute

        def execute(self: CursorWrapper, sql: str, params: "_ExecuteParameters" = None) -> object:
            if sql.startswith("UPDATE") and "webhook_authorization" in sql:
                raise DatabaseError("connection lost")
            return real_execute(self, sql, params)

        monkeypatch.setattr(CursorWrapper, "execute", execute)

    @pytest.mark.parametrize(
        ("fail", "frame"),
        [
            ("_fail_finding_the_agent", "find_agent"),
            ("_fail_locking_the_agent", "set_agent_webhook"),
            ("_fail_storing_the_authorization", "set_webhook_authorization"),
        ],
    )
    def test_an_error_report_hides_the_posted_authorization(
        self, person: User, agent: Agent, monkeypatch: pytest.MonkeyPatch, fail: str, frame: str
    ) -> None:
        # An unexpected failure (the DB going away) is reported to the logs
        # and admins with the request and every frame's locals: the credential
        # must be masked there, in each copy. DEBUG is False, as in production.
        getattr(self, fail)(monkeypatch)
        reports: list[str] = []

        def report(sender: object, request: HttpRequest, **kwargs: object) -> None:
            reporter = ExceptionReporter(request, *sys.exc_info())
            # The text report has the request; the HTML one adds each frame's locals.
            reports.append(reporter.get_traceback_text() + reporter.get_traceback_html())

        got_request_exception.connect(report)
        try:
            response = self._post(
                person, agent, {"webhook_url": HOOK, "webhook_authorization": LEAKY}, hx=False
            )
        finally:
            got_request_exception.disconnect(report)

        assert response.status_code == 500
        (text,) = reports
        assert "connection lost" in text
        assert frame in text  # The failure happened where this case says.
        # The whole value: the report quotes nearby test source, which holds "nul-kkkk".
        assert LEAKY.removeprefix("Bearer ") not in text
        assert "webhook_authorization" in text


def workspace_token_in(html: str) -> tuple[int, str]:
    """(token id, raw token) from the one-time access key panel (K121.2): the
    value its Copy button puts on the clipboard."""
    field = _input_with_id_prefix(html, "ws-key-")
    return int(field.attrs["id"].removeprefix("ws-key-")), field.attrs["data-copy-value"]


@pytest.mark.integration
@pytest.mark.django_db
class TestWorkspaceTokens:
    """K31.1: workspace MCP tokens, issued, rotated and revoked on the agents
    page only (ADR-001, Exceptions), many at once, each on its own."""

    def _issue(self, client: Client, label: str = "Claude") -> tuple[int, str]:
        response = client.post("/agents/workspace-tokens/", {"label": label})
        assert response.status_code == 201
        return workspace_token_in(response.content.decode())

    def test_issuing_shows_the_token_once_and_only_its_prefix_afterwards(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        response = client.post("/agents/workspace-tokens/", {"label": " Claude desktop "})

        assert response.status_code == 201
        assert "no-store" in response["Cache-Control"]
        html = response.content.decode()
        token_id, raw = workspace_token_in(html)
        field = _Outline.of(html).by_id(f"ws-key-{token_id}")
        assert field.attrs["value"] == f"{raw[:10]}{MASK}"
        assert authenticate_token.execute(raw).credential_id == token_id
        later = client.get("/settings/connect-ai/").content.decode()
        assert raw not in later and raw[10:] not in later
        assert f"{raw[:10]}…" in later and "Claude desktop" in later

    def test_several_tokens_work_at_once_and_each_rotates_alone(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)
        first_id, first = self._issue(client, "Claude")
        second_id, second = self._issue(client, "Codex")

        response = client.post(f"/agents/workspace-tokens/{first_id}/rotate/")

        assert response.status_code == 200
        assert "no-store" in response["Cache-Control"]
        new_id, new = workspace_token_in(response.content.decode())
        assert new_id not in {first_id, second_id}
        with pytest.raises(InvalidToken):
            authenticate_token.execute(first)
        assert authenticate_token.execute(new).credential_id == new_id
        assert authenticate_token.execute(second).credential_id == second_id

    def test_revoking_one_leaves_the_others_and_agent_tokens_working(
        self, client: Client, person: User
    ) -> None:
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        agent_raw = generate_agent_token.execute(agent.workspace_id, agent.id)
        client.force_login(person)
        doomed_id, doomed = self._issue(client, "old")
        kept_id, kept = self._issue(client, "Claude")

        response = client.post(f"/agents/workspace-tokens/{doomed_id}/revoke/", follow=True)

        assert response.redirect_chain == [("/settings/connect-ai/", 302)]
        assert "Access key deleted." in response.content.decode()
        with pytest.raises(InvalidToken):
            authenticate_token.execute(doomed)
        assert authenticate_token.execute(kept).credential_id == kept_id
        assert authenticate_token.execute(agent_raw).agent_id == agent.id
        assert doomed[:10] not in response.content.decode()

    def test_a_replayed_rotation_mints_nothing_and_says_so(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)
        token_id, _ = self._issue(client)
        client.post(f"/agents/workspace-tokens/{token_id}/rotate/")

        response = client.post(f"/agents/workspace-tokens/{token_id}/rotate/", follow=True)

        assert response.redirect_chain == [("/settings/connect-ai/", 302)]
        html = response.content.decode()
        assert "This access key no longer exists; it may have been deleted." in html
        assert "ws-key-" not in html
        assert len(list_workspace_tokens.execute(workspace_id_of(person))) == 1

    @pytest.mark.parametrize("action", ["rotate", "revoke"])
    def test_another_workspaces_token_is_untouched(
        self, client: Client, person: User, action: str
    ) -> None:
        theirs = issue_workspace_token.execute(WorkspaceFactory.create().id, "", a_person())
        client.force_login(person)

        response = client.post(f"/agents/workspace-tokens/{theirs.id}/{action}/")

        assert response.status_code in {302, 404}
        assert authenticate_token.execute(theirs.raw).credential_id == theirs.id

    @pytest.mark.parametrize(
        ("path", "label"),
        [
            ("/agents/workspace-tokens/{id}/rotate/", "Replace"),
            ("/agents/workspace-tokens/{id}/revoke/", "Delete"),
        ],
    )
    def test_replace_and_delete_only_post_from_a_confirmation_alertdialog(
        self, client: Client, person: User, path: str, label: str
    ) -> None:
        client.force_login(person)
        token_id, _ = self._issue(client)

        page = _Outline.of(client.get("/settings/connect-ai/").content.decode())

        (action_form,) = page.forms_posting_to(path.format(id=token_id))
        dialog = action_form.closest("dialog")
        assert dialog is not None and dialog.attrs["role"] == "alertdialog"
        assert page.label_of(dialog) and page.description_of(dialog)
        (opener,) = [
            b
            for b in page.buttons_labelled(label)
            if b.attrs.get("commandfor") == dialog.attrs["id"]
        ]
        assert opener.closest("form") is None and opener.attrs["type"] == "button"
        assert opener.attrs["command"] == "show-modal"

    def test_each_replace_and_delete_button_names_its_key(
        self, client: Client, person: User
    ) -> None:
        # Several rows each have a "Replace" and a "Delete": a screen reader
        # listing buttons must tell them apart. The name starts with the
        # visible word (WCAG 2.5.3, label in name).
        client.force_login(person)
        self._issue(client, "Claude desktop")
        self._issue(client, "")
        tokens = list_workspace_tokens.execute(workspace_id_of(person))

        page = _Outline.of(client.get("/settings/connect-ai/").content.decode())

        names = sorted(
            b.attrs.get("aria-label", "")
            for b in page.buttons_labelled("Replace") + page.buttons_labelled("Delete")
            if b.closest("dialog") is None
        )
        expected = sorted(
            f"{verb} {t.label or 'Unlabeled key'} ({t.prefix}…)"
            for t in tokens
            for verb in ("Replace", "Delete")
        )
        assert names == expected

    @pytest.mark.parametrize(
        "path",
        [
            "/agents/workspace-tokens/",
            "/agents/workspace-tokens/1/rotate/",
            "/agents/workspace-tokens/1/revoke/",
        ],
    )
    def test_refuses_get(self, client: Client, person: User, path: str) -> None:
        client.force_login(person)

        assert client.get(path).status_code == 405

    def test_needs_a_signed_in_person(self, client: Client) -> None:
        response = client.post("/agents/workspace-tokens/", {"label": "x"})

        assert response.status_code == 302 and "/login" in response["Location"]

    def test_agents_without_any_token_or_webhook_still_show(
        self, client: Client, person: User
    ) -> None:
        # Sharing MCP is optional: an agent with no credential and no webhook
        # is a normal agent, and a workspace with no workspace token too.
        AgentFactory.create(workspace_id=workspace_id_of(person), name="Offline")
        client.force_login(person)

        html = agents_page(client)
        connect = client.get("/settings/connect-ai/").content.decode()

        assert "Offline" in html and "No token" not in html
        assert "No access keys." in connect


@pytest.mark.integration
@pytest.mark.django_db
class TestWorkspaceTokenInvalidInput:
    @staticmethod
    def _post(person: User, label: str, hx: bool) -> "_MonkeyPatchedWSGIResponse":
        client = Client(raise_request_exception=False)
        client.force_login(person)
        headers = {"HX-Request": "true"} if hx else {}
        return client.post("/agents/workspace-tokens/", {"label": label}, headers=headers)

    @pytest.mark.parametrize("hx", [False, True])
    @pytest.mark.parametrize("debug", [True, False])
    @pytest.mark.parametrize(
        ("label", "message"),
        [
            ("Claude\x00leak", "Null characters are not allowed."),
            ("Claude\x1bleak", "Label cannot contain control or invisible characters."),
            ("Claude‮leak", "Label cannot contain control or invisible characters."),
            ("leak" + "x" * 5000, "Label must be at most 40 characters."),
        ],
    )
    def test_is_refused_with_422_without_echo_and_without_issuing(
        self, person: User, label: str, message: str, debug: bool, hx: bool
    ) -> None:
        with override_settings(DEBUG=debug):
            response = self._post(person, label, hx)

        assert response.status_code == 422
        html = response.content.decode()
        assert "leak" not in html
        error = _Outline.of(html).by_id("workspace-token-error")
        assert (error.attrs["role"], error.text.strip()) == ("alert", message)
        assert _Outline.of(html).by_id("workspace-token-label").attrs["aria-invalid"] == "true"
        assert "open" in _Outline.of(html).by_id("access-keys").attrs  # K121.2
        assert list_workspace_tokens.execute(workspace_id_of(person)) == []

    def test_an_error_report_after_issuing_hides_the_new_token(
        self, person: User, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The token is committed before the page renders: if rendering fails
        # (the DB going away), the report sent to logs and admins must not
        # carry the live token. DEBUG is False, as in production.
        def database_down(workspace_id: int) -> None:
            raise DatabaseError("connection lost")

        monkeypatch.setattr(list_workspace_tokens, "execute", database_down)
        reports: list[str] = []

        def report(sender: object, request: HttpRequest, **kwargs: object) -> None:
            reporter = ExceptionReporter(request, *sys.exc_info())
            reports.append(reporter.get_traceback_text() + reporter.get_traceback_html())

        got_request_exception.connect(report)
        try:
            response = self._post(person, "Claude", hx=False)
        finally:
            got_request_exception.disconnect(report)

        assert response.status_code == 500
        (row,) = WorkspaceToken.objects.all()
        assert row.prefix is not None  # a static token (K107: an OAuth row has none)
        assert reports and all(row.prefix not in r for r in reports)


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("fake_dns")
class TestChangesReachTheWorkspaceWebhook:
    """The agents page publishes as the signed-in person (K31.5.2), with
    credentials shown only as indicators."""

    def test_each_agent_change_names_the_person(self, client: Client, person: User) -> None:
        workspace_id = workspace_id_of(person)
        WorkspaceWebhookFactory.create(workspace_id=workspace_id, enabled=True)
        client.force_login(person)

        board = person.membership.workspace.boards.get()
        client.post(
            f"/b/{board.id}/settings/agents/", {"name": "Coder", "color": AgentColor.PINK.value}
        )
        (coder,) = [a for a in list_agents.execute(workspace_id, within=None) if a.name == "Coder"]
        client.post(
            f"/agents/{coder.id}/webhook/",
            {"webhook_url": "https://coder.example/h", "webhook_authorization": BEARER},
        )
        client.post(f"/agents/{coder.id}/webhook/secret/")

        rows = list(WebhookDelivery.objects.order_by("pk"))
        me = {"kind": "person", "id": person.pk, "name": person.username}
        assert [(row.event, row.payload["actor"]) for row in rows] == [
            ("agent.created", me),
            ("agent.webhook_changed", me),
            ("agent.webhook_secret_rotated", me),
        ]
        for row in rows:
            body = str(row.payload)
            assert BEARER not in body and "coder.example" not in body


# The workspace webhook section (K31.6).
WS_HOOK = "https://manager.example.com/route"
WS_BEARER = "Bearer wsmgr-" + "u" * 32  # pragma: allowlist secret


def _ws_row(person: User) -> WorkspaceWebhook:
    return WorkspaceWebhook.objects.get(workspace_id=workspace_id_of(person))


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("fake_dns")
class TestWorkspaceWebhook:
    @pytest.fixture
    def manager(self, person: User) -> Agent:
        return AgentFactory.create(workspace_id=workspace_id_of(person), name="Router")

    @staticmethod
    def _save(client: Client, manager: Agent, **data: str) -> "_MonkeyPatchedWSGIResponse":
        return client.post(
            "/agents/workspace-webhook/",
            {"manager_agent_id": str(manager.id), "webhook_url": WS_HOOK, **data},
        )

    def test_a_first_save_stores_it_off_without_showing_the_secret(
        self, client: Client, person: User, manager: Agent
    ) -> None:
        client.force_login(person)

        response = self._save(client, manager)

        assert response.status_code == 201
        row = _ws_row(person)
        assert row.enabled is False
        assert row.secret[:12] not in response.content.decode()
        assert "no-store" in response["Cache-Control"]

    def test_a_later_save_keeps_the_secret_and_says_so(
        self, client: Client, person: User, manager: Agent
    ) -> None:
        client.force_login(person)
        self._save(client, manager)
        secret = _ws_row(person).secret

        response = client.post(
            "/agents/workspace-webhook/",
            {"manager_agent_id": str(manager.id), "webhook_url": WS_HOOK + "/v2"},
            follow=True,
        )

        html = response.content.decode()
        assert "Workspace webhook saved. Its signing secret is unchanged." in html
        assert secret not in html
        assert (_ws_row(person).secret, _ws_row(person).url) == (secret, WS_HOOK + "/v2")

    def test_authorization_is_write_only(
        self, client: Client, person: User, manager: Agent
    ) -> None:
        client.force_login(person)

        saved = self._save(client, manager, webhook_authorization=WS_BEARER).content.decode()
        page = agents_page(client)
        kept = self._save(client, manager)  # no field: keep it
        kept_value = _ws_row(person).authorization
        cleared = client.post(
            "/agents/workspace-webhook/",
            {
                "manager_agent_id": str(manager.id),
                "webhook_url": WS_HOOK,
                "webhook_authorization": "",
            },
            follow=True,
        ).content.decode()

        assert WS_BEARER not in saved and WS_BEARER not in page
        assert "Workspace webhook Authorization saved." in saved
        assert kept.status_code == 302 and kept_value == WS_BEARER
        assert "Workspace webhook Authorization removed." in cleared
        assert _ws_row(person).authorization == ""

    @pytest.mark.parametrize(
        "url", ["http://manager.example.com/route", "", "https://[", "https://127.0.0.1/hook"]
    )
    def test_an_invalid_url_is_refused_without_echoing_the_authorization(
        self, client: Client, person: User, manager: Agent, url: str
    ) -> None:
        client.force_login(person)

        response = self._save(client, manager, webhook_url=url, webhook_authorization=WS_BEARER)

        assert response.status_code == 422
        assert WS_BEARER not in response.content.decode()
        assert not WorkspaceWebhook.objects.exists()

    @pytest.mark.parametrize("manager_id", ["", "abc", "0", "9" * 40, "other"])
    def test_a_manager_outside_the_workspace_is_refused(
        self, client: Client, person: User, manager: Agent, manager_id: str
    ) -> None:
        if manager_id == "other":
            manager_id = str(AgentFactory.create().id)
        client.force_login(person)

        response = client.post(
            "/agents/workspace-webhook/",
            {
                "manager_agent_id": manager_id,
                "webhook_url": WS_HOOK,
                "webhook_authorization": WS_BEARER,
            },
        )

        assert response.status_code == 422
        assert WS_BEARER not in response.content.decode()
        assert not WorkspaceWebhook.objects.exists()

    def test_an_invalid_authorization_is_refused_without_echoing_it(
        self, client: Client, person: User, manager: Agent
    ) -> None:
        client.force_login(person)
        self._save(client, manager, webhook_authorization="Bearer kept")

        response = self._save(client, manager, webhook_authorization=LEAKY + "\nX-Evil: 1")

        assert response.status_code == 422
        assert "nul-kkkk" not in response.content.decode()
        assert _ws_row(person).authorization == "Bearer kept"

    @pytest.mark.parametrize("hx", [False, True])
    @pytest.mark.parametrize("debug", [True, False])
    @pytest.mark.parametrize("field", ["webhook_authorization", "webhook_url", "manager_agent_id"])
    def test_a_nul_in_any_field_is_a_422_that_echoes_no_credential(
        self, person: User, manager: Agent, debug: bool, hx: bool, field: str
    ) -> None:
        data = {
            "manager_agent_id": str(manager.id),
            "webhook_url": WS_HOOK,
            "webhook_authorization": LEAKY,
        }
        data[field] += "\x00"
        client = Client(raise_request_exception=False)
        client.force_login(person)
        headers = {"HX-Request": "true"} if hx else {}

        with override_settings(DEBUG=debug):
            response = client.post("/agents/workspace-webhook/", data, headers=headers)

        assert response.status_code == 422
        html = response.content.decode()
        assert "nul-kkkk" not in html and "\x00" not in html
        assert not WorkspaceWebhook.objects.exists()

    def test_overlong_authorization_is_refused_without_echoing_it(
        self, client: Client, person: User, manager: Agent
    ) -> None:
        client.force_login(person)

        response = self._save(client, manager, webhook_authorization="Bearer " + "q" * 1001)

        assert response.status_code == 422
        assert "q" * 100 not in response.content.decode()

    def test_turning_it_on_and_off_by_post_still_works(
        self, client: Client, person: User, manager: Agent
    ) -> None:
        client.force_login(person)
        self._save(client, manager)

        on = client.post("/agents/workspace-webhook/enable/", follow=True).content.decode()
        on_state = _ws_row(person).enabled
        off = client.post("/agents/workspace-webhook/disable/", follow=True).content.decode()

        assert on_state is True and _ws_row(person).enabled is False
        assert "Workspace webhook on: wake-ups now go to the manager agent." in on
        assert "each agent&#x27;s own webhook gets its dispatches again" in off

    def test_rotating_replaces_the_secret_without_showing_it(
        self, client: Client, person: User, manager: Agent
    ) -> None:
        client.force_login(person)
        self._save(client, manager)
        old = _ws_row(person).secret

        response = client.post("/agents/workspace-webhook/secret/")

        new = _ws_row(person).secret
        assert new != old
        assert new[:12] not in response.content.decode()

    def test_send_test_queues_a_test_to_the_workspace_webhook(
        self, client: Client, person: User, manager: Agent, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(Conf, "SYNC", False)
        client.force_login(person)
        self._save(client, manager)

        response = client.post("/agents/workspace-webhook/test/", follow=True)

        (row,) = WebhookDelivery.objects.all()
        assert (row.subscription_id, row.event, row.status) == (
            _ws_row(person).pk,
            "test",
            "pending",
        )
        assert "Test queued for the workspace webhook. Its health shows the result." in (
            response.content.decode()
        )

    @pytest.mark.parametrize(
        "path",
        [
            "/agents/workspace-webhook/enable/",
            "/agents/workspace-webhook/secret/",
            "/agents/workspace-webhook/test/",
        ],
    )
    def test_actions_without_a_webhook_say_so(
        self, client: Client, person: User, path: str
    ) -> None:
        client.force_login(person)

        response = client.post(path, follow=True)

        assert response.redirect_chain == [("/settings/connect-ai/", 302)]
        assert "Save the workspace webhook first." in response.content.decode()
        assert not WebhookDelivery.objects.exists()

    def test_another_workspaces_webhook_is_neither_shown_nor_touched(
        self, client: Client, person: User, manager: Agent
    ) -> None:
        theirs = WorkspaceWebhookFactory.create(url="https://theirs.example/h")
        client.force_login(person)

        html = agents_page(client)
        client.post("/agents/workspace-webhook/enable/")
        client.post("/agents/workspace-webhook/secret/")

        assert "theirs.example" not in html and theirs.secret[:12] not in html
        stored = WorkspaceWebhook.objects.get(pk=theirs.pk)
        assert (stored.enabled, stored.secret) == (False, theirs.secret)

    @pytest.mark.parametrize(
        "path",
        [
            "/agents/workspace-webhook/",
            "/agents/workspace-webhook/enable/",
            "/agents/workspace-webhook/disable/",
            "/agents/workspace-webhook/secret/",
            "/agents/workspace-webhook/test/",
        ],
    )
    def test_refuses_get_and_needs_a_signed_in_person(
        self, client: Client, person: User, path: str
    ) -> None:
        anonymous = client.post(path)
        client.force_login(person)

        assert anonymous.status_code == 302 and "/login" in anonymous["Location"]
        assert client.get(path).status_code == 405

    def test_leaves_the_agent_webhooks_as_they_were(
        self, client: Client, person: User, manager: Agent
    ) -> None:
        set_agent_webhook.execute(manager.workspace_id, manager.id, HOOK, BEARER)
        before = Agent.objects.get(pk=manager.pk)
        client.force_login(person)

        self._save(client, manager, webhook_authorization=WS_BEARER)
        client.post("/agents/workspace-webhook/enable/")
        client.post("/agents/workspace-webhook/secret/")

        after = Agent.objects.get(pk=manager.pk)
        assert (after.webhook_url, after.webhook_secret, after.webhook_authorization) == (
            before.webhook_url,
            before.webhook_secret,
            before.webhook_authorization,
        )

    def test_an_error_report_hides_the_posted_authorization(
        self, person: User, manager: Agent, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The database goes away after set_workspace_webhook has normalized
        # the value into its locals. DEBUG is False, as in production.
        def database_down(workspace_id: int) -> None:
            raise DatabaseError("connection lost")

        monkeypatch.setattr(workspace_webhook_gateway, "lock", database_down)
        reports: list[str] = []

        def report(sender: object, request: HttpRequest, **kwargs: object) -> None:
            reporter = ExceptionReporter(request, *sys.exc_info())
            reports.append(reporter.get_traceback_text() + reporter.get_traceback_html())

        got_request_exception.connect(report)
        client = Client(raise_request_exception=False)
        client.force_login(person)
        try:
            response = self._save(client, manager, webhook_authorization=LEAKY)
        finally:
            got_request_exception.disconnect(report)

        assert response.status_code == 500
        (text,) = reports
        assert "connection lost" in text and "set_workspace_webhook" in text
        assert "nul-kkkk" not in text
        assert "webhook_authorization" in text


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentsPerBoard:
    """K121.4, K409.2: a board's Agents lists only its own agents, each row
    with the start of its role and its badges; New agent creates on the
    board of the URL. (The old /agents/ and its filter: see
    test_board_agents_views.py, TestOldAddresses.)"""

    def _two_boards(self, person: User) -> tuple[Agent, Agent]:
        workspace_id = workspace_id_of(person)
        kanban = BoardFactory.create(workspace_id=workspace_id, name="Kanban IA")
        security = BoardFactory.create(workspace_id=workspace_id, name="Security")
        claude = AgentFactory.create(board=kanban, name="Claude")
        scanner = AgentFactory.create(board=security, name="Scanner")
        return claude, scanner

    def test_each_row_shows_the_role_start_and_its_badges(
        self, client: Client, person: User
    ) -> None:
        claude, scanner = self._two_boards(person)
        AgentFactory.create(board=claude.board, name="Pair")
        AgentFactory.create(board=scanner.board, name="Auditor")
        generate_agent_token.execute(workspace_id_of(person), claude.id)
        WorkspaceWebhookFactory.create(workspace_id=workspace_id_of(person), manager_agent=claude)
        update_agent_role.execute(
            workspace_id_of(person),
            claude.id,
            "**Writes** the code.",
            actor=Actor.person(person.pk),
        )
        client.force_login(person)

        html = client.get(f"/b/{claude.board_id}/settings/agents/").content.decode()

        outline = _Outline.of(html)
        assert _badges(outline, _row(outline, "Claude")) == ["Old key", "Notifications"]
        assert "Writes the code." in " ".join(_row(outline, "Claude").text.split())
        assert "No role yet" in _row(outline, "Pair").text
        assert "Scanner" not in html and "Auditor" not in html

    def test_new_agent_creates_on_the_board_of_the_url(self, client: Client, person: User) -> None:
        _, scanner = self._two_boards(person)
        client.force_login(person)

        response = client.post(
            f"/b/{scanner.board_id}/settings/agents/",
            {"name": "Claude", "color": AgentColor.PINK.value},
        )

        created = Agent.objects.get(name="Claude", board_id=scanner.board_id)
        assert response["Location"] == f"/b/{scanner.board_id}/settings/agents/{created.pk}/"

    def test_a_duplicate_name_on_the_board_is_refused(self, client: Client, person: User) -> None:
        _, scanner = self._two_boards(person)
        client.force_login(person)

        response = client.post(
            f"/b/{scanner.board_id}/settings/agents/",
            {"name": "scanner", "color": AgentColor.PINK.value},
        )

        assert response.status_code == 422
        outline = _Outline.of(response.content.decode())
        assert outline.by_id("new-agent-name").attrs["value"] == "scanner"


@pytest.mark.integration
@pytest.mark.django_db
class TestNoAiConnectedNotice:
    """K121.4: without an OAuth connection or an access key, the page says
    agents only act once an AI is connected, with a link to Connect AI."""

    NOTICE = "No AI is connected yet."

    def test_shows_without_any_connection(self, client: Client, person: User) -> None:
        client.force_login(person)

        outline = _Outline.of(agents_page(client))

        (notice,) = [n for n in outline.nodes if n.attrs.get("data-no-ai") == ""]
        assert self.NOTICE in notice.text
        (link,) = [n for n in outline.nodes if n.tag == "a" and n.closest("div") is notice]
        assert (link.attrs["href"], link.text.strip()) == ("/settings/connect-ai/", "Connect AI")

    def test_hides_with_an_access_key(self, client: Client, person: User) -> None:
        issue_workspace_token.execute(workspace_id_of(person), "Script", a_person())
        client.force_login(person)

        assert self.NOTICE not in agents_page(client)

    def test_hides_with_an_oauth_connection(self, client: Client, person: User) -> None:
        oauth_connection(workspace_id_of(person), person.pk)
        client.force_login(person)

        assert self.NOTICE not in agents_page(client)


def _row(outline: _Outline, name: str) -> _Node:
    """The row link of the one active agent called `name`."""
    (row,) = [
        n
        for n in outline.nodes
        if n.tag == "a"
        and n.attrs.get("class") == "agent-row"
        and n.attrs.get("id", "").startswith("agent-")
        and any(
            c.tag == "strong" and c.text.strip() == name for c in outline.nodes if _is_under(c, n)
        )
    ]
    return row


def _badges(outline: _Outline, row: _Node) -> list[str]:
    return [n.text.strip() for n in outline.nodes if "data-badge" in n.attrs and _is_under(n, row)]


def _is_under(node: _Node, ancestor: _Node) -> bool:
    current = node.parent
    while current is not None and current is not ancestor:
        current = current.parent
    return current is ancestor


@pytest.mark.integration
class TestOAuthConnections:
    """K107.3: Connect AI lists the workspace's OAuth connections ("Connected
    apps" since K121.2) and disconnects them behind a confirmation."""

    @pytest.fixture(autouse=True)
    def public_base_url(self, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = "https://kanban.example.com"

    def _connection(self, person: User, name: str = "Claude") -> WorkspaceToken:
        app = ApplicationFactory.create(
            name=name, redirect_uris="https://claude.ai/api/mcp/auth_callback"
        )
        connection = oauth_connection(workspace_id_of(person), person.pk, app)
        WorkspaceToken.objects.filter(pk=connection.pk).update(label=name)
        connection.refresh_from_db()
        return connection

    def test_lists_each_connection_with_its_client_approver_and_host(
        self, client: Client, person: User
    ) -> None:
        person.first_name, person.last_name = "Ana", "Lima"
        person.save()
        connection = self._connection(person, "Acme MCP")
        # 02:00 UTC is still the previous day in TIME_ZONE (America/Sao_Paulo):
        # the page shows the local date, so a UTC date would be off by one (K137).
        WorkspaceToken.objects.filter(pk=connection.pk).update(
            created_at=datetime(2026, 11, 8, 2, 0, tzinfo=UTC)
        )
        client.force_login(person)

        html = client.get("/settings/connect-ai/").content.decode()

        section = html.split('aria-labelledby="apps-title"')[1].split("</section>")[0]
        assert "Acme MCP" in section and ">Connected<" in section
        assert "Approved by Ana Lima on Nov 7, 2026 · never used · " in section
        assert ">claude.ai</span>" in section
        # Listed apart: the access keys list does not show it.
        keys = html.split('id="access-keys"')[1].split("</details>")[0]
        assert "Acme MCP" not in keys and "No access keys." in keys

    def test_revoke_posts_only_from_a_confirmation_alertdialog(
        self, client: Client, person: User
    ) -> None:
        connection = self._connection(person)
        client.force_login(person)

        page = _Outline.of(client.get("/settings/connect-ai/").content.decode())

        (form,) = page.forms_posting_to(f"/agents/oauth-connections/{connection.pk}/revoke/")
        dialog = form.closest("dialog")
        assert dialog is not None and dialog.attrs["role"] == "alertdialog"
        assert page.label_of(dialog) == "Disconnect Claude?"
        (opener,) = [
            b
            for b in page.buttons_labelled("Disconnect")
            if b.attrs.get("commandfor") == dialog.attrs["id"]
        ]
        assert opener.attrs["aria-label"] == "Disconnect Claude"

    def test_revoking_ends_the_connection(self, client: Client, person: User) -> None:
        connection = self._connection(person)
        client.force_login(person)

        response = client.post(f"/agents/oauth-connections/{connection.pk}/revoke/", follow=True)

        assert response.redirect_chain == [("/settings/connect-ai/", 302)]
        assert "App disconnected." in response.content.decode()
        connection.refresh_from_db()
        assert connection.revoked_by_id == person.pk
        assert "Nothing connected yet" in response.content.decode()

    def test_cannot_revoke_another_workspaces_connection(
        self, client: Client, person: User
    ) -> None:
        stranger = MembershipFactory.create().user
        theirs = self._connection(stranger)
        client.force_login(person)

        response = client.post(f"/agents/oauth-connections/{theirs.pk}/revoke/")

        assert response.status_code == 404
        theirs.refresh_from_db()
        assert theirs.revoked_at is None


class _FirstLayer(HTMLParser):
    """What a person meets on a page without opening "Technical details"
    (K121.2): its text and what a screen reader announces (aria-label, a
    field's placeholder and value). Scripts, styles and hidden inputs are not
    read; anything inside an element marked data-technical is skipped."""

    VOID = _Outline.VOID
    UNREAD = frozenset({"script", "style"})

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._open: list[tuple[str, bool]] = []  # (tag, skipped)

    @classmethod
    def text_of(cls, html: str) -> str:
        reader = cls()
        reader.feed(html)
        return " ".join(reader.parts)

    def _skipping(self) -> bool:
        return bool(self._open) and self._open[-1][1]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        named = {k: v or "" for k, v in attrs}
        skipped = self._skipping() or tag in self.UNREAD or "data-technical" in named
        if not skipped and named.get("type") != "hidden":
            self.parts += [named[k] for k in ("aria-label", "placeholder", "value") if named.get(k)]
        if tag not in self.VOID:
            self._open.append((tag, skipped))

    def handle_endtag(self, tag: str) -> None:
        while self._open and self._open.pop()[0] != tag:
            pass

    def handle_data(self, data: str) -> None:
        if not self._skipping():
            self.parts.append(data)


JARGON = ("as_agent", "header", "prefix", "token", "revoke", "rotate")


def _jargon_in(html: str) -> list[str]:
    text = _FirstLayer.text_of(html).lower()
    return [word for word in JARGON if word in text]


@pytest.mark.integration
@pytest.mark.django_db
class TestConnectAi:
    """K121.2 (Design: K121 prototype B v3): Connect AI puts the status first
    (nothing connected, or the connected apps), keeps access keys in a closed
    "Advanced" section, and the technical words in "Technical details"."""

    LEAD = (
        "Let an AI assistant, such as Claude, read your boards and update tasks for you."
        " You set this up once for the whole workspace."
    )
    OFF_NOTE = (
        "Signing in from an AI app is turned off on this server. Use an access key"
        " instead, or ask whoever runs Symban to turn it on."
    )

    @pytest.fixture(autouse=True)
    def public_base_url(self, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = "https://kanban.example.com"

    def _get(self, client: Client, person: User) -> str:
        client.force_login(person)
        response = client.get("/settings/connect-ai/")
        assert response.status_code == 200
        return response.content.decode()

    @staticmethod
    def _wizard_opener(page: _Outline) -> _Node:
        # The assistant itself (<dialog id="connect-wizard">) is K121.3's.
        opener = page.by_id("connect-app")
        assert (opener.tag, opener.attrs["type"]) == ("button", "button")
        assert opener.attrs["command"] == "show-modal"
        assert opener.attrs["commandfor"] == "connect-wizard"
        return opener

    def test_first_visit_says_nothing_is_connected_and_offers_to_connect(
        self, client: Client, person: User
    ) -> None:
        html = self._get(client, person)

        page = _Outline.of(html)
        assert self.LEAD in " ".join(html.split())
        section = page.by_id("apps-title").closest("section")
        assert section is not None
        assert "Not connected" in section.text and "Nothing connected yet" in section.text
        assert "pick your app, paste one address and approve" in section.text
        assert self._wizard_opener(page).text.strip() == "Connect an AI app"
        keys = page.by_id("access-keys")
        assert keys.tag == "details" and "open" not in keys.attrs
        assert "Advanced: access keys" in " ".join(keys.text.split())
        assert "No access keys." in keys.text

    def test_in_use_lists_the_connected_apps_and_keeps_keys_closed(
        self, client: Client, person: User
    ) -> None:
        app = ApplicationFactory.create(
            name="Claude", redirect_uris="https://claude.ai/api/mcp/auth_callback"
        )
        connection = oauth_connection(workspace_id_of(person), person.pk, app)
        WorkspaceToken.objects.filter(pk=connection.pk).update(label="Claude")
        issue_workspace_token.execute(workspace_id_of(person), "Build server", a_person())

        page = _Outline.of(self._get(client, person))

        assert page.by_id("apps-title").text.strip() == "Connected apps"
        assert self._wizard_opener(page).text.strip() == "Connect an app"
        (apps,) = [n for n in page.nodes if n.attrs.get("aria-label") == "Connected apps"]
        assert "Claude" in apps.text and "Connected" in apps.text
        assert "Nothing connected yet" not in page.nodes[0].text
        keys = page.by_id("access-keys")
        assert "open" not in keys.attrs
        assert "Build server" in keys.text and "starts with" in keys.text

    def test_with_sign_in_off_only_access_keys_are_offered(
        self, client: Client, person: User, settings: Any
    ) -> None:
        settings.PUBLIC_BASE_URL = ""

        html = self._get(client, person)

        page = _Outline.of(html)
        section = page.by_id("apps-title").closest("section")
        assert section is not None
        assert self.OFF_NOTE in " ".join(section.text.split())
        assert "paste one address" not in section.text
        assert "open" in page.by_id("access-keys").attrs
        assert self._wizard_opener(page)

    def test_a_new_key_shows_once_with_show_copy_and_opens_advanced(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        response = client.post("/agents/workspace-tokens/", {"label": "Build server"})

        assert "no-store" in response["Cache-Control"]
        html = response.content.decode()
        page = _Outline.of(html)
        token_id, raw = workspace_token_in(html)
        assert "open" in page.by_id("access-keys").attrs
        key = page.by_id(f"ws-key-{token_id}")
        assert key.attrs["value"] == f"{raw[:10]}{MASK}" and key.attrs["data-revealed"] == raw
        shown = [b for b in page.nodes if b.attrs.get("data-reveal") == key.attrs["id"]]
        copied = [b for b in page.nodes if b.attrs.get("data-copy") == key.attrs["id"]]
        assert [b.text.strip() for b in shown + copied] == ["Show", "Copy"]
        assert "Copy this key now" in html and "You won't see it again." in html

    @pytest.mark.parametrize("state", ["first", "in use", "sign-in off", "new key"])
    def test_the_first_layer_has_no_technical_words(
        self, client: Client, person: User, settings: Any, state: str
    ) -> None:
        if state == "in use":
            app = ApplicationFactory.create(name="Claude")
            oauth_connection(workspace_id_of(person), person.pk, app)
            issue_workspace_token.execute(workspace_id_of(person), "", a_person())
        if state == "sign-in off":
            settings.PUBLIC_BASE_URL = ""
        client.force_login(person)
        if state == "new key":
            html = client.post("/agents/workspace-tokens/", {"label": ""}).content.decode()
        else:
            html = client.get("/settings/connect-ai/").content.decode()

        assert _jargon_in(html) == []

    def test_technical_details_hold_the_technical_words(self, client: Client, person: User) -> None:
        client.force_login(person)

        html = client.post("/agents/workspace-tokens/", {"label": ""}).content.decode()

        page = _Outline.of(html)
        (details,) = [n for n in page.nodes if "data-technical" in n.attrs]
        assert details.tag == "details" and "open" not in details.attrs
        text = " ".join(details.text.split())
        assert text.startswith("Technical details")
        assert "as_agent" in text and "Authorization: Bearer" in text and "prefix" in text


@pytest.mark.integration
@pytest.mark.django_db
class TestAiShell:
    """K121.1: Connect AI holds the MCP connection (OAuth and workspace
    tokens); agents are each board's (K409.2). Since K409.3 Connect AI is the
    workspace's own page, without the "AI & agents" nav. Each page has only
    its own blocks."""

    @pytest.fixture(autouse=True)
    def public_base_url(self, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = "https://kanban.example.com"

    def test_connect_page_shows_the_connection_and_no_agents(
        self, client: Client, person: User
    ) -> None:
        AgentFactory.create(workspace_id=workspace_id_of(person), name="Coder")
        issue_workspace_token.execute(workspace_id_of(person), "Claude desktop", a_person())
        client.force_login(person)

        response = client.get("/settings/connect-ai/")

        assert response.status_code == 200
        assert "no-store" in response["Cache-Control"]
        html = response.content.decode()
        # The address is for the assistant (K121.3), which opens over this page.
        assert response.context["oauth_mcp_url"] == "https://kanban.example.com/mcp"
        assert 'aria-labelledby="apps-title"' in html and 'id="access-keys"' in html
        assert "Claude desktop" in html
        assert "data-board-group" not in html and "Coder" not in html

    def test_agents_page_shows_only_the_agents(self, client: Client, person: User) -> None:
        AgentFactory.create(workspace_id=workspace_id_of(person), name="Coder")
        issue_workspace_token.execute(workspace_id_of(person), "Claude desktop", a_person())
        client.force_login(person)

        html = agents_page(client)

        assert 'class="agent-row"' in html and "Coder" in html
        assert "oauth-connections-title" not in html and "workspace-tokens-title" not in html
        assert "kanban.example.com/mcp" not in html and "Claude desktop" not in html

    def test_connect_ai_has_no_nav_of_its_own(self, client: Client, person: User) -> None:
        # K409.3: no "AI & agents" nav; the account menu opens it.
        client.force_login(person)

        html = client.get("/settings/connect-ai/").content.decode()

        assert 'aria-label="AI and agents"' not in html

    def test_a_token_just_issued_shows_on_connect_ai(self, client: Client, person: User) -> None:
        client.force_login(person)

        response = client.post("/agents/workspace-tokens/", {"label": "Claude"})

        html = response.content.decode()
        assert "<title>Connect AI · Settings · Symban</title>" in html
        assert workspace_token_in(html)[1]

    def test_connect_page_refuses_post(self, client: Client, person: User) -> None:
        client.force_login(person)

        assert client.post("/settings/connect-ai/").status_code == 405

    def test_connect_page_needs_a_signed_in_person(self, client: Client) -> None:
        response = client.get("/settings/connect-ai/")

        assert response.status_code == 302 and "/login" in response["Location"]


def _edit_form(outline: _Outline, agent_id: int) -> _Node:
    (form,) = outline.forms_posting_to(f"/agents/{agent_id}/edit/")
    return form


@pytest.mark.integration
@pytest.mark.django_db
class TestEditAgent:
    """K121.4: name and color in the agent's Profile (its modal before
    K409.2, K109.1 before it), through the use case of the MCP
    `update_agent` tool."""

    @pytest.fixture
    def coder(self, person: User) -> Agent:
        return AgentFactory.create(workspace_id=workspace_id_of(person), name="Coder")

    def test_the_row_leads_to_the_agent_s_page(
        self, client: Client, person: User, coder: Agent
    ) -> None:
        client.force_login(person)

        outline = _Outline.of(agents_page(client))

        row = outline.by_id(f"agent-{coder.pk}")
        assert (row.tag, row.attrs["href"]) == (
            "a",
            f"/b/{coder.board_id}/settings/agents/{coder.pk}/",
        )
        assert outline.forms_posting_to(f"/agents/{coder.pk}/edit/") == []

    def test_the_page_fills_the_profile_with_the_agent(
        self, client: Client, person: User, coder: Agent
    ) -> None:
        client.force_login(person)

        outline = _Outline.of(agent_page(client, coder))

        name = outline.by_id("edit-name")
        assert name.attrs["value"] == "Coder"
        assert _edit_form(outline, coder.pk).attrs["method"] == "post"
        (checked,) = [
            n
            for n in outline.nodes
            if n.attrs.get("id", "").startswith("edit-color-") and "checked" in n.attrs
        ]
        assert checked.attrs["value"] == coder.color

    def test_save_stores_it_and_goes_back_to_the_page(
        self, client: Client, person: User, coder: Agent
    ) -> None:
        client.force_login(person)

        response = client.post(
            f"/agents/{coder.pk}/edit/", {"name": " Coder  2 ", "color": "pink"}, follow=True
        )

        coder.refresh_from_db()
        assert (coder.name, coder.color) == ("Coder 2", "pink")
        assert response.redirect_chain == [
            (f"/b/{coder.board_id}/settings/agents/{coder.pk}/", 302)
        ]
        assert "Coder 2 saved." in response.content.decode()

    @pytest.mark.parametrize(
        ("data", "message"),
        [
            ({"name": "  ", "color": "orange"}, "Agent name is required."),
            ({"name": "x" * 41, "color": "orange"}, "Agent name must be at most 40 characters."),
            ({"name": "Coder", "color": "red"}, "Pick one of the agent colors."),
            ({"name": "reviewer", "color": "orange"}, "An agent with this name already exists"),
        ],
    )
    def test_an_error_comes_back_on_the_form_with_what_was_typed(
        self, client: Client, person: User, coder: Agent, data: dict[str, str], message: str
    ) -> None:
        AgentFactory.create(workspace_id=workspace_id_of(person), name="Reviewer")
        client.force_login(person)

        response = client.post(f"/agents/{coder.pk}/edit/", data)

        assert response.status_code == 422
        outline = _Outline.of(response.content.decode())
        # K409.2: the agent's page comes back, the error in its Profile.
        name = outline.by_id("edit-name")
        assert name.closest("form") is _edit_form(outline, coder.pk)
        assert name.attrs["aria-invalid"] == "true"
        assert outline.description_of(name).startswith(message)
        assert name.attrs["value"] == data["name"]
        coder.refresh_from_db()
        assert (coder.name, coder.color) == ("Coder", "orange")

    def test_after_an_error_every_link_of_the_page_is_absolute(
        self, client: Client, person: User, coder: Agent
    ) -> None:
        # K121.4 review: a 422 answers at the POST's URL; /agents/<id>/edit/
        # is POST-only, so a relative link resolved against it is a 405.
        # Every link of the page must name its path.
        AgentFactory.create(workspace_id=workspace_id_of(person), name="Reviewer")
        client.force_login(person)

        response = client.post(f"/agents/{coder.pk}/edit/", {"name": "reviewer", "color": "orange"})

        assert response.status_code == 422
        outline = _Outline.of(response.content.decode())
        relative = [
            n.attrs["href"]
            for n in outline.nodes
            if n.tag == "a" and not n.attrs.get("href", "/").startswith(("/", "#", "http"))
        ]
        assert relative == []

    def test_an_agent_of_another_workspace_is_404(self, client: Client, person: User) -> None:
        foreign = AgentFactory.create(name="Foreign")
        client.force_login(person)

        response = client.post(f"/agents/{foreign.pk}/edit/", {"name": "Mine", "color": "pink"})

        assert response.status_code == 404
        foreign.refresh_from_db()
        assert foreign.name == "Foreign"

    def test_the_change_is_published_as_the_person(
        self, client: Client, person: User, coder: Agent
    ) -> None:
        WorkspaceWebhookFactory.create(workspace_id=workspace_id_of(person), enabled=True)
        client.force_login(person)

        client.post(f"/agents/{coder.pk}/edit/", {"name": "Coder 2", "color": "orange"})

        (row,) = WebhookDelivery.objects.all()
        assert (row.event, row.payload["actor"]["id"]) == ("agent.updated", person.pk)
        assert row.payload["change"]["details"] == {"name": {"from": "Coder", "to": "Coder 2"}}


def _png_upload(name: str = "me.png") -> SimpleUploadedFile:
    buffer = io.BytesIO()
    Image.new("RGB", (300, 200), (0, 128, 0)).save(buffer, "PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


@pytest.mark.integration
@pytest.mark.django_db
class TestEditAgentImage:
    """K219.2: Image above Name in the agent's Profile (Upload image, Remove),
    through update_agent, the use case of the MCP tool."""

    @pytest.fixture
    def coder(self, person: User) -> Agent:
        return AgentFactory.create(workspace_id=workspace_id_of(person), name="Coder")

    def _post(self, client: Client, coder: Agent, **extra: object) -> "_MonkeyPatchedWSGIResponse":
        return client.post(
            f"/agents/{coder.pk}/edit/", {"name": coder.name, "color": coder.color, **extra}
        )

    def test_the_list_row_draws_the_image_or_the_initials_with_the_avatar_partial(
        self, client: Client, person: User, coder: Agent
    ) -> None:
        # K219.4: the agents list uses tasks/_avatar.html, like the card.
        drawn = AgentFactory.create(
            workspace_id=workspace_id_of(person), name="Design", image_id=uuid4()
        )
        client.force_login(person)

        html = agents_page(client)

        with_image = html[html.index(f'id="agent-{drawn.pk}"') :]
        with_image = with_image[: with_image.index("</a>")]
        assert f'<img src="/avatars/{drawn.image_id}.webp" alt=""' in with_image
        assert "av-photo" in with_image and "rounded-[9px]" in with_image
        initials = html[html.index(f'id="agent-{coder.pk}"') :]
        initials = initials[: initials.index("</a>")]
        assert re.search(
            r'rounded-\[9px\] text-white" aria-hidden="true" style="background-color: var\(--agent-orange\)">C',
            initials,
        )

    def test_the_page_has_an_image_field_above_name(
        self, client: Client, person: User, coder: Agent
    ) -> None:
        client.force_login(person)

        page = agent_page(client, coder)

        outline = _Outline.of(page)
        form = _edit_form(outline, coder.pk)
        field = outline.by_id("edit-image")
        assert form.attrs["enctype"] == "multipart/form-data"
        assert field.closest("form") is form
        assert (field.attrs["type"], field.attrs["name"]) == ("file", "image")
        assert field.attrs["accept"] == "image/png,image/jpeg,image/webp"
        assert (
            outline.description_of(field) == "PNG, JPEG or WebP, up to 2 MB. Cropped to a square."
        )
        assert page.index('id="edit-image"') < page.index('id="edit-name"')
        # Nothing to remove yet.
        assert [n for n in outline.nodes if n.attrs.get("name") == "remove_image"] == []

    def test_upload_stores_it_and_shows_it_on_the_page(
        self, client: Client, person: User, coder: Agent
    ) -> None:
        client.force_login(person)

        response = self._post(client, coder, image=_png_upload())

        coder.refresh_from_db()
        assert coder.image_id is not None
        assert response.status_code == 302
        outline = _Outline.of(agent_page(client, coder))
        url = f"/avatars/{coder.image_id}.webp"
        row_images = [n for n in outline.nodes if n.tag == "img" and n.attrs["src"] == url]
        # The page's head and the 72 px preview; the name is beside each,
        # so the image is decorative.
        assert len(row_images) == 2
        assert {n.attrs["alt"] for n in row_images} == {""}
        remove = outline.by_id("edit-remove-image")
        assert (remove.attrs["type"], remove.attrs["name"]) == ("checkbox", "remove_image")
        label = remove.closest("label")
        assert label is not None
        assert label.text.strip() == "Remove image"

    def test_remove_clears_the_image(self, client: Client, person: User, coder: Agent) -> None:
        client.force_login(person)
        self._post(client, coder, image=_png_upload())
        coder.refresh_from_db()
        assert coder.image_id is not None

        response = self._post(client, coder, remove_image="1")

        coder.refresh_from_db()
        assert (response.status_code, coder.image_id) == (302, None)

    @pytest.mark.parametrize(
        ("upload", "message"),
        [
            (
                SimpleUploadedFile("x.svg", b"<svg onload='alert(1)'/>"),
                "Use a PNG, JPEG or WebP image.",
            ),
            (
                SimpleUploadedFile("big.png", b"\0" * (2 * 1024 * 1024 + 1)),
                "This image is 2.1 MB. The limit is 2 MB.",
            ),
        ],
    )
    def test_a_refused_file_comes_back_on_the_image_field(
        self,
        client: Client,
        person: User,
        coder: Agent,
        upload: SimpleUploadedFile,
        message: str,
    ) -> None:
        client.force_login(person)

        response = self._post(client, coder, name="Renamed", image=upload)

        assert response.status_code == 422
        outline = _Outline.of(response.content.decode())
        field = outline.by_id("edit-image")
        assert field.attrs["aria-invalid"] == "true"
        assert outline.description_of(field) == message
        assert outline.by_id("edit-name").attrs["value"] == "Renamed"
        coder.refresh_from_db()
        assert (coder.name, coder.image_id) == ("Coder", None)

    def test_without_storage_the_field_is_not_there(
        self, client: Client, person: User, coder: Agent
    ) -> None:
        client.force_login(person)
        storages = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=storages):
            outline = _Outline.of(agent_page(client, coder))

        assert [n for n in outline.nodes if n.attrs.get("id") == "edit-image"] == []
        assert "enctype" not in _edit_form(outline, coder.pk).attrs


@pytest.mark.integration
@pytest.mark.django_db
class TestArchiveAgent:
    """K109.3: Archive on the agent's page and Restore on its board's Agents
    (K409.2), through the use cases
    of the MCP archive_agent and unarchive_agent tools."""

    @pytest.fixture
    def world(self) -> World:
        return World()

    @pytest.fixture
    def member(self, world: World) -> User:
        return MembershipFactory.create(workspace=world.board.workspace).user

    def _page(self, client: Client, world: World) -> _Outline:
        return _Outline.of(agent_page(client, world.coder))

    def test_archive_asks_first_saying_what_it_releases(
        self, client: Client, world: World, member: User
    ) -> None:
        client.force_login(member)

        outline = self._page(client, world)

        dialog_id = f"confirm-archive-{world.coder.pk}"
        (button,) = [n for n in outline.nodes if n.attrs.get("commandfor") == dialog_id]
        assert (button.text.strip(), button.attrs["command"]) == ("Archive Coder", "show-modal")
        dialog = outline.by_id(dialog_id)
        assert outline.label_of(dialog) == "Archive Coder?"
        body = " ".join(outline.description_of(dialog).split())
        assert body == (
            "It will be unassigned from 2 open tasks and its 1 open approval request will "
            "be withdrawn. Its MCP token stops working and no webhooks are sent to it. Its "
            "history stays. You can restore it later."
        )
        buttons = [n for n in outline.nodes if n.tag == "button" and n.closest("dialog") is dialog]
        assert [(b.text.strip(), "autofocus" in b.attrs) for b in buttons] == [
            ("Cancel", True),
            ("Archive agent", False),
        ]
        (form,) = outline.forms_posting_to(f"/agents/{world.coder.pk}/archive/")
        assert form.closest("dialog") is dialog

    def test_the_webhook_manager_cannot_be_archived_and_says_why(
        self, client: Client, world: World, member: User
    ) -> None:
        WorkspaceWebhookFactory.create(workspace=world.board.workspace, manager_agent=world.coder)
        client.force_login(member)

        outline = self._page(client, world)

        assert not [
            n
            for n in outline.nodes
            if n.attrs.get("commandfor") == f"confirm-archive-{world.coder.pk}"
        ]
        (button,) = [
            n
            for n in outline.nodes
            if n.attrs.get("aria-describedby") == f"manager-note-{world.coder.pk}"
        ]
        assert ("disabled" in button.attrs, button.text.strip()) == (True, "Archive Coder")
        assert outline.description_of(button) == (
            "Handles the workspace notifications. Choose another agent for that before archiving."
        )

    def test_archiving_moves_it_to_the_archived_section(
        self, client: Client, world: World, member: User
    ) -> None:
        client.force_login(member)

        response = client.post(f"/agents/{world.coder.pk}/archive/", follow=True)

        assert response.redirect_chain == [(f"/b/{world.board.id}/settings/agents/", 302)]
        assert Agent.objects.get(pk=world.coder.pk).archived_at is not None
        html = response.content.decode()
        assert "Coder archived: unassigned from 2 open tasks, 1 approval request withdrawn." in html
        outline = _Outline.of(html)
        section = outline.by_id(f"archived-agents-{world.board.id}")
        assert section.tag == "details" and "open" not in section.attrs
        assert "Archived (1)" in section.text and "Coder" in section.text
        (restore,) = outline.forms_posting_to(f"/agents/{world.coder.pk}/restore/")
        assert restore.closest("details") is section
        assert f'href="/b/{world.board.id}/settings/agents/{world.coder.pk}/"' not in html

    def test_restore_brings_it_back(self, client: Client, world: World, member: User) -> None:
        client.force_login(member)
        client.post(f"/agents/{world.coder.pk}/archive/")

        response = client.post(f"/agents/{world.coder.pk}/restore/", follow=True)

        assert Agent.objects.get(pk=world.coder.pk).archived_at is None
        html = response.content.decode()
        assert "Coder restored." in html
        assert response.redirect_chain[-1] == (
            f"/b/{world.coder.board_id}/settings/agents/{world.coder.pk}/",
            302,
        )
        assert "Coder is archived." not in html
        assert len(_Outline.of(html).forms_posting_to(f"/agents/{world.coder.pk}/archive/")) == 1

    def test_archiving_the_manager_is_refused_with_its_reason(
        self, client: Client, world: World, member: User
    ) -> None:
        WorkspaceWebhookFactory.create(workspace=world.board.workspace, manager_agent=world.coder)
        client.force_login(member)

        response = client.post(f"/agents/{world.coder.pk}/archive/", follow=True)

        assert Agent.objects.get(pk=world.coder.pk).archived_at is None
        assert "This agent manages the workspace webhook. Choose another manager first." in (
            response.content.decode()
        )

    @pytest.mark.parametrize("action", ["archive", "restore"])
    def test_an_agent_of_another_workspace_is_404(
        self, client: Client, person: User, action: str
    ) -> None:
        foreign = AgentFactory.create()
        client.force_login(person)

        assert client.post(f"/agents/{foreign.pk}/{action}/").status_code == 404

    def test_the_archive_is_published_as_the_person(
        self, client: Client, world: World, member: User
    ) -> None:
        WorkspaceWebhookFactory.create(workspace=world.board.workspace, enabled=True)
        client.force_login(member)

        client.post(f"/agents/{world.coder.pk}/archive/")

        (row,) = WebhookDelivery.objects.filter(event="agent.archived")
        assert row.payload["actor"]["id"] == member.pk

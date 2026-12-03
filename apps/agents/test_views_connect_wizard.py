"""K121.3: the "Connect an AI app" assistant on Connect AI. Its own test file
next to test_views.py, because K121.2 and K121.4 change that file at the
same time; the helpers come from it."""

from typing import Any

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.agents.domain.connect_apps import CONNECT_APPS
from apps.agents.test_views import _Node, _Outline, person, workspace_id_of
from apps.agents.usecases import list_workspace_tokens
from apps.oauth.domain.discovery import mcp_resource

__all__ = ["person"]  # the fixture, imported so the tests here can use it

PUBLIC_URL = "https://kanban.example.com"


def _text(node: _Node) -> str:
    return " ".join(node.text.split())


def _with_attr(page: _Outline, name: str, value: str) -> list[_Node]:
    return [n for n in page.nodes if n.attrs.get(name) == value]


def _radios(page: _Outline, name: str) -> dict[str, _Node]:
    return {
        n.attrs["value"]: n
        for n in page.nodes
        if n.tag == "input" and n.attrs.get("type") == "radio" and n.attrs.get("name") == name
    }


def _label_text(radio: _Node) -> str:
    label = radio.closest("label")
    assert label is not None
    return _text(label)


def _connect_page(client: Client, user: User) -> _Outline:
    client.force_login(user)
    return _Outline.of(client.get("/settings/connect-ai/").content.decode())


def _wizard(page: _Outline) -> _Node:
    dialogs = _with_attr(page, "id", "connect-wizard")
    assert [d.tag for d in dialogs] == ["dialog"]
    return dialogs[0]


def _inside(node: _Node, ancestor: _Node) -> bool:
    parent = node.parent
    while parent is not None and parent is not ancestor:
        parent = parent.parent
    return parent is ancestor


@pytest.mark.integration
@pytest.mark.django_db
class TestConnectWizard:
    @pytest.fixture(autouse=True)
    def _oauth_on(self, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = PUBLIC_URL

    def test_a_button_opens_the_wizard_dialog(self, client: Client, person: User) -> None:
        page = _connect_page(client, person)

        wizard = _wizard(page)
        assert page.label_of(wizard) == "Connect an AI app"
        # The one opener is Connect AI's own button (K121.2, #connect-app).
        openers = _with_attr(page, "commandfor", "connect-wizard")
        assert [(b.tag, b.attrs.get("id"), b.attrs.get("command"), _text(b)) for b in openers] == [
            ("button", "connect-app", "show-modal", "Connect an AI app")
        ]

    def test_first_step_asks_which_app_with_every_choice_enabled(
        self, client: Client, person: User
    ) -> None:
        page = _connect_page(client, person)

        choices = _radios(page, "cw-app")
        assert list(choices) == ["claude", "chatgpt", "grok", "other", "script"]
        assert [n for n in choices.values() if "disabled" in n.attrs] == []
        assert "checked" in choices["claude"].attrs
        assert _label_text(choices["script"]) == (
            "A script or tool without sign-in Uses an access key. For technical setups."
        )
        assert "Signing in from an AI app is turned off" not in _text(_wizard(page))

    def test_shows_the_symban_address_to_copy(self, client: Client, person: User) -> None:
        page = _connect_page(client, person)

        addresses = _with_attr(page, "id", "cw-address")
        assert [n.tag for n in addresses] == ["input"]
        address = addresses[0]
        assert _inside(address, _wizard(page))
        assert address.attrs["value"] == mcp_resource(PUBLIC_URL)
        assert "readonly" in address.attrs
        assert [b.tag for b in _with_attr(page, "data-copy", "cw-address")] == ["button"]

    @pytest.mark.parametrize(
        ("key", "expected"),
        [
            (
                "claude",
                [
                    "Add Symban to Claude",
                    "In Claude",
                    "Open Customize, then Connectors.",
                    "Click + Add, then Add custom connector.",
                    "Free allows one app added this way",
                    "If Claude asks for a key instead of a sign-in page",
                ],
            ),
            (
                "chatgpt",
                [
                    "Add Symban to ChatGPT",
                    "click +, then Add custom MCP server.",
                    "choose Public endpoint and paste the address",
                    "Create as a plugin",
                    "ChatGPT may only read your boards, not change them",
                ],
            ),
            (
                "grok",
                [
                    "Add Symban to Grok",
                    "Where do you use Grok?",
                    "Open grok.com/connectors.",
                    "Click New Connector, then Custom.",
                    "an admin adds Symban first in the xAI console",
                    "ask: Add the MCP server at and paste the address.",
                    "listed under Installed in Connect apps.",
                    "Grok Bot can only use the apps your admin allowed for the team",
                ],
            ),
            (
                "other",
                [
                    "Add Symban to your app",
                    "In your app",
                    "Look in its settings for Add connector or Add MCP server.",
                    "If your app asks for a key instead of a sign-in page",
                ],
            ),
        ],
    )
    def test_second_step_shows_the_steps_of_each_app(
        self, client: Client, person: User, key: str, expected: list[str]
    ) -> None:
        page = _connect_page(client, person)

        panels = _with_attr(page, "data-cw-app", key)
        assert len(panels) == 1
        text = _text(panels[0])
        assert [line for line in expected if line not in text] == []

    def test_grok_asks_where_it_is_used_with_one_panel_per_place(
        self, client: Client, person: User
    ) -> None:
        page = _connect_page(client, person)

        places = _radios(page, "cw-grok-place")
        assert {value: _label_text(node) for value, node in places.items()} == {
            "grok-com": "grok.com",
            "grok-bot": "Grok Bot",
        }
        assert "checked" in places["grok-com"].attrs
        (bot,) = _with_attr(page, "data-cw-place", "grok-bot")
        assert "In Grok Bot" in _text(bot)
        assert "If Grok Bot asks for a key" in _text(bot)

    def test_another_app_links_to_the_public_repository_in_a_new_tab(
        self, client: Client, person: User
    ) -> None:
        # K323.2: Claude Code, Codex and Cursor connect with the installer
        # published at github.com/Oslecto/symban.
        page = _connect_page(client, person)

        (panel,) = _with_attr(page, "data-cw-place", "other-app")
        links = [
            (n.attrs.get("target"), _text(n))
            for n in page.nodes
            if n.tag == "a"
            and n.attrs.get("href") == "https://github.com/Oslecto/symban"
            and _inside(n, panel)
        ]
        assert links == [("_blank", "github.com/Oslecto/symban(opens in new tab)")]
        assert "Claude Code, Codex or Cursor" in _text(panel)

    def test_every_app_and_place_comes_from_the_one_list_of_steps(
        self, client: Client, person: User
    ) -> None:
        page = _connect_page(client, person)

        assert [n.attrs["data-cw-app"] for n in page.nodes if "data-cw-app" in n.attrs] == [
            app.key for app in CONNECT_APPS
        ]
        assert [n.attrs["data-cw-place"] for n in page.nodes if "data-cw-place" in n.attrs] == [
            place.key for app in CONNECT_APPS for place in app.places
        ]

    def test_last_step_says_sign_in_and_approve_and_done_reloads_the_page(
        self, client: Client, person: User
    ) -> None:
        page = _connect_page(client, person)

        steps = _with_attr(page, "data-cw-step", "3")
        assert len(steps) == 1
        step = steps[0]
        assert "Sign in and click Approve." in _text(step)
        (done,) = [n for n in page.nodes if n.tag == "a" and _text(n) == "Done"]
        assert _inside(done, step) and done.attrs["href"] == "/settings/connect-ai/"


@pytest.mark.integration
@pytest.mark.django_db
class TestConnectWizardWithOAuthOff:
    @pytest.fixture(autouse=True)
    def _oauth_off(self, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = ""

    def test_only_the_access_key_path_is_enabled(self, client: Client, person: User) -> None:
        page = _connect_page(client, person)

        choices = _radios(page, "cw-app")
        assert list(choices) == ["claude", "chatgpt", "grok", "other", "script"]
        assert [k for k, n in choices.items() if "disabled" in n.attrs] == [
            "claude",
            "chatgpt",
            "grok",
            "other",
        ]
        assert [k for k, n in choices.items() if "checked" in n.attrs] == ["script"]
        assert "Signing in from an AI app is turned off on this server." in _text(_wizard(page))

    def test_has_no_address_and_no_app_steps(self, client: Client, person: User) -> None:
        page = _connect_page(client, person)

        assert _with_attr(page, "id", "cw-address") == []
        assert [n for n in page.nodes if "data-cw-app" in n.attrs] == []
        assert _with_attr(page, "data-cw-step", "3") == []


@pytest.mark.integration
@pytest.mark.django_db
class TestConnectWizardScriptPath:
    def test_creates_an_access_key_through_the_existing_route(
        self, client: Client, person: User
    ) -> None:
        page = _connect_page(client, person)
        wizard = _wizard(page)
        (form,) = [
            f for f in page.forms_posting_to("/agents/workspace-tokens/") if _inside(f, wizard)
        ]
        assert form.attrs["method"] == "post"
        (field,) = [
            n
            for n in page.nodes
            if n.tag == "input" and _inside(n, form) and n.attrs.get("name") == "label"
        ]
        (label,) = [
            n for n in page.nodes if n.tag == "label" and n.attrs.get("for") == field.attrs["id"]
        ]
        assert _text(label) == "Key name (optional)"

        response = client.post("/agents/workspace-tokens/", {"label": "Build server"})

        assert response.status_code == 201
        tokens = list_workspace_tokens.execute(workspace_id_of(person))
        assert [t.label for t in tokens] == ["Build server"]
        assert "Build server" in response.content.decode()

"""The software factory landing (K337, Design's v4 approved by the owner on
request 330): a public page at /software-factory/ in the home's layout,
with the bug and feature walk-through, the three controls and sign-up
calls that carry the page's utm values. The words are a draft until the
Growth card G20."""

import re
from html import unescape
from pathlib import Path
from typing import Any

import pytest
from django.test import Client

from apps.workspaces._signup_helpers import open_signup_settings
from apps.workspaces.factories import UserFactory
from core._brand_helpers import assert_beta_beside_the_logo_link
from core._node_helpers import run_node_test

URL = "/software-factory/"
SIGNUP = "/signup/?utm_source=symban.app&utm_medium=landing&utm_campaign=software-factory"
JS_TEST = Path(__file__).parent / "static" / "core" / "software_factory.test.js"


def _text(fragment: str) -> str:
    """A fragment's visible text, whitespace collapsed."""
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _all(html: str, tag: str) -> list[str]:
    return [_text(h) for h in re.findall(rf"<{tag}\b.*?</{tag}>", html, flags=re.S)]


def _region(html: str, opening: str, tag: str) -> str:
    found = re.search(rf"{re.escape(opening)}.*?</{tag}>", html, flags=re.S)
    assert found is not None, opening
    return found.group(0)


def _hrefs(html: str, label: str) -> list[str]:
    """The href of every link whose text is `label`."""
    return [
        unescape(href)
        for href, text in re.findall(r'<a href="([^"]*)"[^>]*>\s*([^<]+?)\s*</a>', html)
        if text == label
    ]


@pytest.fixture
def signup_open(settings: Any) -> None:
    """Any: pytest-django's settings wrapper is untyped."""
    open_signup_settings(settings)


@pytest.mark.integration
@pytest.mark.django_db
class TestSoftwareFactoryPage:
    def test_is_public_with_its_own_title_and_description(
        self, client: Client, settings: Any
    ) -> None:
        settings.PUBLIC_BASE_URL = "https://symban.app"

        response = client.get(URL)

        assert response.status_code == 200
        assert [t.name for t in response.templates][:2] == [
            "core/software_factory.html",
            "base.html",
        ]
        html = response.content.decode()
        assert "<title>Symban: an AI software factory where you keep the decisions</title>" in html
        assert (
            '<meta name="description" content="AI agents triage bugs, fix them and build '
            "features on a shared board. Every decision that is yours waits for you on the "
            'card. Free while in beta.">'
        ) in html
        assert '<link rel="canonical" href="https://symban.app/software-factory/">' in html

    def test_has_the_home_header_with_beta_under_the_logo(self, client: Client) -> None:
        assert_beta_beside_the_logo_link(client.get(URL).content.decode(), "logo")

    def test_the_path_without_the_slash_redirects_to_it(self, client: Client) -> None:
        response = client.get("/software-factory")

        assert (response.status_code, response["Location"]) == (301, URL)

    def test_rejects_post(self, client: Client) -> None:
        assert client.post(URL).status_code == 405

    def test_has_one_h1_and_the_approved_sections_in_order(self, client: Client) -> None:
        html = client.get(URL).content.decode()

        assert _all(html, "h1") == ["Agents run the factory. You keep the decisions."]
        assert _all(html, "h2") == [
            "Pick a card and walk it through the board",
            "Three controls, on every board",
            "Put your factory on a board",
        ]
        controls = _region(html, '<section id="controls"', "section")
        assert _all(controls, "h3") == [
            "Approval on the card",
            "A Markdown playbook per board",
            "Every agent's status",
        ]

    def test_every_sign_up_call_carries_the_landing_utm(
        self, client: Client, signup_open: None
    ) -> None:
        html = client.get(URL).content.decode()

        # Header, hero, final call and footer.
        assert _hrefs(html, "Create free account") == [SIGNUP] * 4
        assert "Free while in beta" in _text(_region(html, '<section id="hero"', "section"))
        assert "Start with just your email." in _text(
            _region(html, '<section id="hero"', "section")
        )

    def test_signed_in_the_calls_go_to_the_boards(self, client: Client) -> None:
        client.force_login(UserFactory.create())

        html = client.get(URL).content.decode()

        assert "Create free account" not in html
        assert _hrefs(html, "Go to your boards") == ["/boards/"] * 4

    def test_with_sign_up_closed_there_is_only_sign_in(self, client: Client, settings: Any) -> None:
        settings.SIGNUP_ENABLED = False

        html = client.get(URL).content.decode()

        assert "Create free account" not in html
        assert _hrefs(html, "Sign in") == ["/login/", "/login/"]

    def test_without_js_each_card_is_an_ordered_list_of_steps(self, client: Client) -> None:
        html = client.get(URL).content.decode()
        walk = _region(html, '<section id="walk-through"', "section")

        # The tabs only make sense with the script, which shows them.
        tabs = _region(walk, '<div class="sf-tabs"', "div")
        assert " hidden" in tabs.split(">", 1)[0]
        assert _all(walk, "h3") == [
            "A bug from Sentry, on the board “Symban — Bugs”",
            "A new feature, on the board “Symban”",
        ]
        bug = _region(walk, '<div class="sf-story" id="story-bug"', "ol")
        feature = _region(walk, '<div class="sf-story" id="story-feature"', "ol")
        assert _all(bug, "h4") == [
            "An error reaches production",
            "The Triager sorts it",
            "The Investigator finds the cause",
            "The Reproducer proves it",
            "The Fixer fixes the cause",
            "The Reviewer merges",
            "A person deploys",
            "The card closes itself",
        ]
        assert _all(feature, "h4") == [
            "An idea lands in the Backlog",
            "You put it in To do",
            "Design asks you to decide",
            "Dev splits it into small PRs",
            "Dev builds it, test first",
            "Review checks every criterion",
            "Done, with the history on the card",
        ]
        # The one step that waits on a person asks with options.
        assert len(re.findall(r"data-ask=", walk)) == 1

    def test_the_example_boards_never_call_the_server(self, client: Client) -> None:
        walk = _region(client.get(URL).content.decode(), '<section id="walk-through"', "section")

        for call in ("<a ", "<form", "hx-", "fetch("):
            assert call not in walk, call

    def test_loads_its_script_and_has_no_prototype_theme_switch(self, client: Client) -> None:
        html = client.get(URL).content.decode()

        assert '<script src="/static/core/software_factory.js" defer></script>' in html
        assert client.get("/static/core/software_factory.js").status_code == 200
        assert "Switch theme" not in html
        assert "prototype" not in html.lower()

    def test_has_no_usage_numbers_and_no_images(self, client: Client) -> None:
        html = client.get(URL).content.decode()
        main = _region(html, "<main", "main")

        assert "<img" not in main
        # Digits only as step counts and card keys, never a usage claim.
        claims = re.findall(
            r"\b\d[\d,.]*\s*(?:%|\+|teams|users|agents|companies|bugs)", _text(main)
        )
        assert claims == []


@pytest.mark.unit
def test_the_walk_through_script() -> None:
    run_node_test(JS_TEST)

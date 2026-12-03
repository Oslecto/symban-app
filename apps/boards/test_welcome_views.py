"""The onboarding assistant (K189.1, option C "AI first"): one question per
screen under /boards/welcome/. One test class per screen."""

import re
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.test import Client, override_settings

from apps.agents.domain.connect_apps import CONNECT_APPS
from apps.boards._page_helpers import board_page
from apps.boards.domain.board_build import build_key
from apps.boards.domain.entities import BoardData
from apps.boards.domain.onboarding import start_message
from apps.boards.domain.process_models import PROCESS_MODELS
from apps.boards.domain.templates import board_template
from apps.boards.usecases import create_board, list_boards, list_columns
from apps.oauth.factories import ApplicationFactory, oauth_connection
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


def workspace_id_of(user: User) -> int:
    return user.membership.workspace_id


def heading(text: str) -> str:
    """The screen's <h1>, without its tags: what a person reads first."""
    match = re.search(r"<h1[^>]*>(.*?)</h1>", text, re.S)
    assert match is not None
    return re.sub(r"<[^>]+>", "", match.group(1)).strip()


def visible_text(fragment: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", fragment)).strip()


@pytest.mark.integration
@pytest.mark.django_db
class TestWelcomeAppScreen:
    """Step 1: which AI app the person uses."""

    def test_anonymous_is_sent_to_sign_in(self, client: Client) -> None:
        response = client.get("/boards/welcome/")

        assert response["Location"] == "/login/?next=/boards/welcome/"

    def test_asks_which_ai_app_with_the_apps_of_connect_ai(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        response = client.get("/boards/welcome/")

        assert response.status_code == 200
        assert heading(response.text) == "Let your AI set up Symban for you"
        assert "Step 1 of 3" in response.text
        assert re.findall(r'name="app" value="([^"]+)"', response.text) == [
            app.key for app in CONNECT_APPS
        ]
        assert '<form method="get" action="/boards/welcome/connect/"' in response.text

    def test_keeps_the_app_picked_before_when_coming_back(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        text = client.get("/boards/welcome/?app=grok").text

        assert re.findall(r'name="app" value="([^"]+)" checked', text) == ["grok"]

    def test_offers_a_small_way_out_without_an_ai_app(self, client: Client, person: User) -> None:
        client.force_login(person)

        text = client.get("/boards/welcome/").text

        assert '<a href="/boards/welcome/board/"' in text
        assert "No AI app? Make a board myself" in visible_text(text)


@pytest.mark.integration
@pytest.mark.django_db
class TestWelcomeConnectScreen:
    """Step 2: add Symban to that app; the page notices the connection."""

    @pytest.fixture(autouse=True)
    # Any: pytest-django's `settings` fixture (a SettingsWrapper it does not export).
    def public_base_url(self, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = "https://symban.example.com"

    def test_shows_the_address_and_only_the_steps_of_the_app(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        response = client.get("/boards/welcome/connect/?app=claude")

        assert response.status_code == 200
        assert heading(response.text) == "Add Symban to Claude"
        assert "Step 2 of 3" in response.text
        assert 'value="https://symban.example.com/mcp"' in response.text
        assert "<strong>Customize</strong>" in response.text
        assert "Plugins" not in response.text  # ChatGPT's steps
        assert '<a href="/boards/welcome/?app=claude"' in response.text  # Back

    def test_an_app_used_in_two_places_shows_both(self, client: Client, person: User) -> None:
        client.force_login(person)

        text = visible_text(client.get("/boards/welcome/connect/?app=grok").text)

        assert "On grok.com" in text
        assert "On Grok Bot" in text

    def test_another_app_links_to_the_public_repository(self, client: Client, person: User) -> None:
        # K323.2: the installer for Claude Code, Codex and Cursor.
        client.force_login(person)

        text = client.get("/boards/welcome/connect/?app=other").text

        assert re.findall(r'<a href="https://github\.com/Oslecto/symban"[^>]*>([^<]*)<', text) == [
            "github.com/Oslecto/symban"
        ]

    @pytest.mark.parametrize("query", ["?app=nope", ""])
    def test_an_unknown_app_goes_back_to_the_choice(
        self, client: Client, person: User, query: str
    ) -> None:
        client.force_login(person)

        response = client.get(f"/boards/welcome/connect/{query}")

        assert (response.status_code, response["Location"]) == (302, "/boards/welcome/")

    def test_waits_for_the_connection_checking_every_5_seconds(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        text = client.get("/boards/welcome/connect/?app=claude").text

        assert "Waiting for Claude… this page updates by itself." in text
        assert 'hx-get="/boards/welcome/connect/?app=claude"' in text
        assert "hx-trigger=\"every 5s [document.visibilityState === 'visible']\"" in text
        assert "/boards/welcome/talk/" in text  # "I've done it", not the primary Continue
        assert "is connected" not in text

    def test_the_check_answers_no_content_while_nothing_is_connected(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)
        oauth_connection(WorkspaceFactory.create().pk, person.pk)  # another workspace's

        response = client.get("/boards/welcome/connect/?app=claude", headers={"HX-Request": "true"})

        assert response.status_code == 204
        assert response.content == b""
        assert "HX-Request" in response["Vary"]

    def test_the_check_says_which_app_connected_and_lets_the_person_go_on(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)
        oauth_connection(
            workspace_id_of(person), person.pk, ApplicationFactory.create(name="Claude")
        )

        response = client.get("/boards/welcome/connect/?app=claude", headers={"HX-Request": "true"})

        assert response.status_code == 200
        assert 'hx-swap-oob="innerHTML:#wl-connect-status"' in response.text
        assert "Claude is connected." in visible_text(response.text)
        assert re.search(
            r'<a href="/boards/welcome/talk/\?app=claude"[^>]*>Continue</a>', response.text
        )
        assert "hx-get" not in response.text  # the check stops
        assert "HX-Request" in response["Vary"]

    def test_an_app_already_connected_shows_at_once(self, client: Client, person: User) -> None:
        client.force_login(person)
        oauth_connection(
            workspace_id_of(person), person.pk, ApplicationFactory.create(name="ChatGPT")
        )

        text = client.get("/boards/welcome/connect/?app=claude").text

        assert "ChatGPT is connected." in visible_text(text)
        assert "hx-get" not in text

    def test_points_to_an_access_key_for_apps_that_ask_for_one(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        text = client.get("/boards/welcome/connect/?app=other").text

        assert "My app asks for a key instead" in text
        assert '<a href="/settings/connect-ai/"' in text

    @override_settings(PUBLIC_BASE_URL="")
    def test_without_sign_in_on_the_server_it_offers_only_the_key(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        text = client.get("/boards/welcome/connect/?app=claude").text

        assert "Signing in from an AI app is turned off here." in text
        assert "hx-get" not in text
        assert '<a href="/settings/connect-ai/"' in text


@pytest.mark.integration
@pytest.mark.django_db
class TestWelcomeTalkScreen:
    """Step 3: the sentence to send; the page opens the board the AI makes."""

    def test_gives_the_sentence_to_send_to_the_app(self, client: Client, person: User) -> None:
        client.force_login(person)

        response = client.get("/boards/welcome/talk/?app=claude")

        assert response.status_code == 200
        assert heading(response.text) == "Tell Claude what you do"
        assert "Step 3 of 3" in response.text
        assert f">{start_message()}</textarea>" in response.text
        assert 'data-copy="wl-start"' in response.text
        assert '<a href="/boards/welcome/connect/?app=claude"' in response.text  # Back

    def test_without_a_known_app_it_says_your_ai(self, client: Client, person: User) -> None:
        client.force_login(person)

        text = client.get("/boards/welcome/talk/").text

        assert heading(text) == "Tell your AI what you do"
        assert '<a href="/boards/welcome/"' in text  # Back to the choice

    def test_checks_its_own_address_every_5_seconds_while_visible(
        self, client: Client, person: User
    ) -> None:
        # Under /boards/ (K183: a check outside it does not get through),
        # with what the page shows, so an unchanged list answers 204.
        client.force_login(person)

        text = client.get("/boards/welcome/talk/?app=claude").text

        assert f'hx-get="/boards/welcome/talk/?app=claude&amp;seen={build_key(None)}"' in text
        assert "hx-trigger=\"every 5s [document.visibilityState === 'visible']\"" in text


@pytest.mark.integration
@pytest.mark.django_db
class TestWelcomeBoardScreen:
    """The way out without an AI app: name a board and pick the kind of work."""

    def test_asks_for_a_name_and_the_kind_of_work(self, client: Client, person: User) -> None:
        client.force_login(person)

        response = client.get("/boards/welcome/board/")

        assert response.status_code == 200
        assert heading(response.text) == "Name your board"
        assert re.findall(r'name="area" value="([^"]+)"', response.text) == [
            model.key for model in PROCESS_MODELS
        ]
        generic = PROCESS_MODELS[-1]
        assert re.findall(r'name="area" value="([^"]+)" checked', response.text) == [generic.key]
        assert f'name="name" value="{generic.board_name}"' in response.text
        assert "key_prefix" not in response.text
        assert '<a href="/boards/welcome/"' in response.text  # Back

    def test_each_kind_of_work_shows_the_stages_the_board_starts_with(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        text = visible_text(client.get("/boards/welcome/board/").text)

        sales = next(model for model in PROCESS_MODELS if model.key == "sales")
        assert " → ".join(board_template(sales.template).columns) in text

    def test_creates_the_board_from_the_area_and_opens_it(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)
        workspace_id = workspace_id_of(person)

        response = client.post("/boards/welcome/board/", {"name": "Sales team", "area": "sales"})

        [board] = list_boards.execute(workspace_id, within=None)
        assert (response.status_code, response["Location"]) == (302, f"{board_page(board.pk)}")
        assert board.name == "Sales team"
        assert board.key_prefix == "S"
        sales = next(model for model in PROCESS_MODELS if model.key == "sales")
        assert [c.name for c in list_columns.execute(workspace_id, board.pk)] == list(
            board_template(sales.template).columns
        )

    def test_the_board_opens_with_the_agents_off_invitation(
        self, client: Client, person: User
    ) -> None:
        # K180: a board made from a form opens the "Agents off" popover once.
        client.force_login(person)

        opened = client.post(
            "/boards/welcome/board/", {"name": "Sales", "area": "sales"}, follow=True
        )

        assert re.search(r'<div id="agents-chip"[^>]*data-auto-open', opened.text)

    def test_a_blank_name_comes_back_with_the_error_on_its_field(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        response = client.post("/boards/welcome/board/", {"name": "  ", "area": "sales"})

        assert response.status_code == 422
        assert 'aria-invalid="true"' in response.text
        assert "Board name is required." in response.text
        assert re.findall(r'name="area" value="([^"]+)" checked', response.text) == ["sales"]
        assert list_boards.execute(workspace_id_of(person), within=None) == []

    def test_a_name_over_80_characters_comes_back_with_the_error_on_its_field(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        response = client.post("/boards/welcome/board/", {"name": "x" * 81, "area": "sales"})

        assert response.status_code == 422
        assert 'aria-invalid="true"' in response.text
        assert "Board name must be at most 80 characters." in response.text
        assert list_boards.execute(workspace_id_of(person), within=None) == []

    def test_a_name_already_used_comes_back_with_the_error(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)
        create_board.execute(workspace_id_of(person), BoardData(name="Sales"))

        response = client.post("/boards/welcome/board/", {"name": "sales", "area": "sales"})

        assert response.status_code == 422
        assert "already" in response.text
        assert len(list_boards.execute(workspace_id_of(person), within=None)) == 1

    def test_an_unknown_kind_of_work_comes_back_with_an_error(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        response = client.post("/boards/welcome/board/", {"name": "Sales", "area": "astrology"})

        assert response.status_code == 422
        assert "Pick the kind of work." in response.text
        assert list_boards.execute(workspace_id_of(person), within=None) == []


# The Design's rule for every screen (K189, the owner's rules for the home): no
# MCP, connector, server, routine, Coordinator, /loop nor tool names.
JARGON = re.compile(r"mcp|connector|server|routine|coordinator|/loop|\b[a-z]+_[a-z_]+\b", re.I)


def screen_words(text: str) -> str:
    """What the screen says in its own words: the <section> of the screen,
    without the app's own menus and what the person types into the app
    (<strong>/<em> in the steps: the person must find "Add custom
    connector" as the app spells it)."""
    match = re.search(r'<section class="wl .*?</section>', text, re.S)
    assert match is not None
    section = re.sub(r"<(strong|em)>.*?</\1>", "", match.group(0), flags=re.S)
    return visible_text(section)


@pytest.mark.integration
@pytest.mark.django_db
class TestWelcomeCopy:
    """K189.3: every screen of the welcome speaks plainly, for any team."""

    @pytest.fixture(autouse=True)
    # Any: pytest-django's `settings` fixture (a SettingsWrapper it does not export).
    def public_base_url(self, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = "https://symban.example.com"

    @pytest.mark.parametrize(
        "path",
        [
            "/boards/welcome/",
            *[f"/boards/welcome/connect/?app={app.key}" for app in CONNECT_APPS],
            "/boards/welcome/talk/?app=claude",
            "/boards/welcome/board/",
        ],
    )
    def test_a_screen_without_a_board_speaks_without_jargon(
        self, client: Client, person: User, path: str
    ) -> None:
        client.force_login(person)

        words = screen_words(client.get(path).text)

        assert JARGON.findall(words) == []

    def test_the_screens_with_a_board_speak_without_jargon(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))

        for path in (
            "/boards/welcome/talk/?app=claude",
            f"/boards/welcome/ready/?board={board.id}",
        ):
            assert JARGON.findall(screen_words(client.get(path).text)) == [], path

    def test_connected_and_signing_in_turned_off_speak_without_jargon(
        self, client: Client, person: User, settings: Any
    ) -> None:
        client.force_login(person)
        oauth_connection(
            workspace_id_of(person), person.pk, ApplicationFactory.create(name="Claude")
        )
        connected = client.get("/boards/welcome/connect/?app=claude").text
        settings.PUBLIC_BASE_URL = ""
        turned_off = client.get("/boards/welcome/connect/?app=claude").text

        assert JARGON.findall(screen_words(connected)) == []
        assert JARGON.findall(screen_words(turned_off)) == []

    def test_the_rule_catches_jargon(self) -> None:
        # The check above would pass on any text if the pattern were wrong.
        page = (
            '<section class="wl x"><p>Add the MCP server, then the routine.</p>'
            "<p>Call list_tasks.</p><p><strong>Add connector</strong></p></section>"
        )

        assert JARGON.findall(screen_words(page)) == ["MCP", "server", "routine", "list_tasks"]

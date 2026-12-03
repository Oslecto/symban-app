import hashlib
import json
import re
import struct
from html import unescape
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest
from django.contrib.auth.models import User
from django.test import Client
from pytest_django import DjangoAssertNumQueries

from apps.boards._page_helpers import board_page
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board
from apps.workspaces._signup_helpers import open_signup_settings
from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.people import avatar_color
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory
from core._brand_helpers import assert_beta_beside_the_logo_link

# Throwaway credentials of the test user below, not a real secret.
TEST_PASSWORD = "correct-horse-battery-staple"  # pragma: allowlist secret
TEST_LOGIN = {"email": "ana@example.com", "password": TEST_PASSWORD}
INCORRECT_LOGIN = b"Incorrect email or password. Please try again."
# A page of the app in base.html for a person without boards: /boards/ only
# redirects (to the welcome, K189.3).
SIGNED_IN_PAGE = "/boards/welcome/"


def _menu_items(html: str) -> list[str]:
    """The account menu's links in order, "|" for each divider between
    groups, up to the theme picker."""
    menu = html[html.index('id="account-menu"') : html.index("data-theme-picker")]
    found = re.findall(r'<a href="[^"]*"[^>]*>([^<]+)</a>|<hr\b', menu)
    return [unescape(text) if text else "|" for text in found]


def _signed_out(client: Client) -> bool:
    """The app (`/boards/`) sends whoever is not signed in to sign in; `/`
    is the public site for everyone (K183)."""
    return bool(client.get("/boards/").get("Location") == "/login/?next=/boards/")


@pytest.fixture
def user(db: None) -> User:
    return User.objects.create_user(username="ana", email="ana@example.com", password=TEST_PASSWORD)


@pytest.mark.integration
class TestHealthz:
    # The literal path (not `reverse`) is on purpose: railway.toml points the
    # platform health check at `/healthz`, so the test pins the URL itself.
    def test_responds_200_without_login(self, client: Client) -> None:
        response = client.get("/healthz")

        assert response.status_code == 200
        assert response.content == b"ok"

    def test_rejects_post_with_csrf_forbidden(self) -> None:
        # The test client skips CSRF by default, which made POST look like a
        # 405 from require_GET. A real client hits CsrfViewMiddleware first.
        response = Client(enforce_csrf_checks=True).post("/healthz")

        assert response.status_code == 403

    @pytest.mark.django_db
    def test_does_not_touch_the_database(
        self, client: Client, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        # The platform polls this endpoint; a DB outage must not take the
        # process down with it.
        with django_assert_num_queries(0):
            client.get("/healthz")


@pytest.mark.integration
@pytest.mark.django_db
class TestMyBoards:
    """K183: `/boards/` is the app's home (what `/` did before): the last
    board, or the onboarding of a workspace without boards."""

    def test_anonymous_is_sent_to_sign_in(self, client: Client) -> None:
        response = client.get("/boards/")

        assert (response.status_code, response["Location"]) == (302, "/login/?next=/boards/")

    def test_without_boards_opens_the_welcome(self, client: Client, user: User) -> None:
        # K189.3: a workspace without boards starts the onboarding assistant.
        client.force_login(user)

        response = client.get("/boards/")

        assert (response.status_code, response["Location"]) == (302, "/boards/welcome/")

    def test_the_welcome_is_where_a_new_workspace_lands(self, client: Client, user: User) -> None:
        client.force_login(user)

        response = client.get("/boards/", follow=True)

        assert response.templates[0].name == "boards/welcome/app.html"
        assert "Let your AI set up Symban for you" in response.text

    def test_an_htmx_request_is_no_poll_any_more(self, client: Client, user: User) -> None:
        # The old onboarding page polled /boards/ (204 or HX-Redirect, K149).
        # Its talk screen now checks its own URL (K189.2), so /boards/ has
        # one answer whatever the header.
        client.force_login(user)

        response = client.get("/boards/", headers={"HX-Request": "true"})

        assert (response.status_code, response["Location"]) == (302, "/boards/welcome/")
        assert "HX-Request" not in response.get("Vary", "")

    def test_opens_the_first_board_of_the_person_workspace(self, client: Client) -> None:
        mine, theirs = WorkspaceFactory.create(), WorkspaceFactory.create()
        person = MembershipFactory.create(workspace=mine).user
        create_board.execute(theirs.id, BoardData(name="A secret board"))
        create_board.execute(mine.id, BoardData(name="Prospecting"))
        dev = create_board.execute(mine.id, BoardData(name="Dev"))
        client.force_login(person)

        response = client.get("/boards/")

        assert response.status_code == 302
        assert response["Location"] == f"{board_page(dev.id)}"

    def test_ignores_a_remembered_board_that_is_not_in_the_workspace(self, client: Client) -> None:
        # The session can outlive the board (deleted) or point at another
        # workspace's board (session reused after a membership change).
        workspace = WorkspaceFactory.create()
        person = MembershipFactory.create(workspace=workspace).user
        dev = create_board.execute(workspace.id, BoardData(name="Dev"))
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Theirs"))
        client.force_login(person)
        session = client.session
        session["last_board_id"] = theirs.id
        session.save()

        response = client.get("/boards/")

        assert response["Location"] == f"{board_page(dev.id)}"

    def test_creates_the_personal_workspace_on_the_first_visit(self, client: Client) -> None:
        ana = UserFactory.create(first_name="Ana", last_name="Example")
        client.force_login(ana)

        client.get("/boards/")
        first = User.objects.get(pk=ana.pk).membership.workspace
        client.get("/boards/")
        second = User.objects.get(pk=ana.pk).membership.workspace

        assert first.name == "Ana Example's workspace"
        assert second.pk == first.pk


@pytest.mark.integration
@pytest.mark.django_db
class TestLoginRequired:
    def test_login_page_is_public(self, client: Client) -> None:
        response = client.get("/login/")

        assert response.status_code == 200
        assert "base.html" in [template.name for template in response.templates]
        assert b'name="email"' in response.content
        assert b'name="username"' not in response.content
        assert b'name="password"' in response.content

    def test_admin_keeps_its_own_login(self, client: Client) -> None:
        # Staff sign in to the admin on its own page, not through /login/.
        response = client.get("/admin/")

        assert response["Location"] == "/admin/login/?next=/admin/"
        assert client.get("/admin/login/").status_code == 200


@pytest.mark.integration
@pytest.mark.django_db
class TestLogin:
    def test_valid_credentials_sign_in_and_go_home(self, client: Client, user: User) -> None:
        response = client.post("/login/", TEST_LOGIN)

        assert response.status_code == 302
        assert response["Location"] == "/boards/"
        assert client.get("/boards/")["Location"] == "/boards/welcome/"

    def test_email_is_case_insensitive(self, client: Client, user: User) -> None:
        response = client.post("/login/", {**TEST_LOGIN, "email": "Ana@Example.COM"})

        assert response["Location"] == "/boards/"

    def test_username_does_not_sign_in(self, client: Client, user: User) -> None:
        response = client.post("/login/", {"email": "ana", "password": TEST_PASSWORD})

        assert response.status_code == 200
        assert _signed_out(client)

    def test_wrong_password_shows_an_error_and_stays_anonymous(
        self, client: Client, user: User
    ) -> None:
        response = client.post("/login/", {**TEST_LOGIN, "password": "wrong"})

        assert response.status_code == 200
        assert INCORRECT_LOGIN in response.content
        assert _signed_out(client)

    def test_unknown_email_shows_the_same_error(self, client: Client, user: User) -> None:
        # Same message as a wrong password: the page must not reveal which
        # emails have an account.
        response = client.post("/login/", {**TEST_LOGIN, "email": "nobody@example.com"})

        assert INCORRECT_LOGIN in response.content

    def test_inactive_person_cannot_sign_in(self, client: Client, user: User) -> None:
        user.is_active = False
        user.save()

        response = client.post("/login/", TEST_LOGIN)

        assert INCORRECT_LOGIN in response.content
        assert _signed_out(client)

    def test_shared_email_signs_nobody_in(self, client: Client, user: User) -> None:
        # Django does not make User.email unique; with two matches there is no
        # way to know who is signing in, so nobody is.
        User.objects.create_user(username="ana2", email="ANA@example.com", password=TEST_PASSWORD)

        response = client.post("/login/", TEST_LOGIN)

        assert INCORRECT_LOGIN in response.content
        assert _signed_out(client)

    def test_error_marks_both_fields_invalid_in_an_alert(self, client: Client, user: User) -> None:
        html = client.post("/login/", {**TEST_LOGIN, "password": "wrong"}).content.decode()

        assert '<div id="login-error" role="alert"' in html
        assert html.count('aria-invalid="true"') == 2
        assert html.count('aria-describedby="login-error"') == 2

    def test_blank_form_has_no_alert(self, client: Client) -> None:
        html = client.get("/login/").content.decode()

        assert 'role="alert"' not in html
        assert 'aria-invalid="true"' not in html

    def test_honors_the_next_parameter(self, client: Client, user: User) -> None:
        response = client.post("/login/?next=/healthz", TEST_LOGIN)

        assert response["Location"] == "/healthz"

    @pytest.mark.parametrize("next_url", ["https://evil.example", "//evil.example/"])
    def test_next_on_another_domain_goes_home(
        self, client: Client, user: User, next_url: str
    ) -> None:
        # An open redirect after sign-in would let a phishing link bounce a
        # freshly authenticated person to an attacker's page.
        response = client.post(f"/login/?next={next_url}", TEST_LOGIN)

        assert response.status_code == 302
        assert response["Location"] == "/boards/"


@pytest.mark.integration
@pytest.mark.django_db
class TestAdminLogin:
    def test_admin_still_signs_in_by_username(self, client: Client, user: User) -> None:
        user.is_staff = True
        user.save()

        response = client.post(
            "/admin/login/?next=/admin/", {"username": "ana", "password": TEST_PASSWORD}
        )

        assert response["Location"] == "/admin/"


@pytest.mark.integration
@pytest.mark.django_db
class TestLogout:
    def test_post_signs_out_and_goes_to_signed_out(self, client: Client, user: User) -> None:
        client.force_login(user)

        response = client.post("/logout/")

        assert response.status_code == 302
        assert response["Location"] == "/signed-out/"
        assert _signed_out(client)

    def test_signed_out_page_is_public_and_links_to_sign_in(self, client: Client) -> None:
        response = client.get("/signed-out/")

        html = response.content.decode()
        assert response.status_code == 200
        assert "You've signed out" in html
        assert "Your agents keep working on assigned tasks while you're away." in html
        assert '<a href="/login/"' in html
        assert "Sign in again" in html

    def test_get_does_not_sign_out(self, client: Client, user: User) -> None:
        # Logging out on GET would let any <img src="/logout/"> sign a person out.
        client.force_login(user)

        response = client.get("/logout/")

        assert response.status_code == 405
        assert not _signed_out(client)


@pytest.mark.integration
@pytest.mark.django_db
class TestHeader:
    def test_avatar_opens_a_menu_with_name_and_email(self, client: Client) -> None:
        person = UserFactory.create(first_name="Ana", last_name="Example", email="ana@example.com")
        client.force_login(person)

        html = client.get(SIGNED_IN_PAGE).content.decode()

        assert 'id="account-menu"' in html
        assert "data-menu" in html
        assert '<summary aria-label="Account menu for Ana Example"' in html
        assert '<p class="truncate text-sm font-semibold text-text">Ana Example</p>' in html
        assert '<p class="truncate text-xs text-text-3">ana@example.com</p>' in html

    def test_menu_has_account_settings_and_a_red_sign_out_post(
        self, client: Client, user: User
    ) -> None:
        client.force_login(user)

        html = client.get(SIGNED_IN_PAGE).content.decode()

        assert 'href="/settings/account/"' in html
        assert "Account settings" in html
        # POST, not a link: LogoutView refuses GET.
        assert '<form method="post" action="/logout/"' in html
        assert 'text-err">Sign out</button>' in html
        assert "Log out" not in html

    def test_menu_links_to_connect_ai(self, client: Client, user: User) -> None:
        # K121.1, K409.3: "Connect AI" (it was "AI & agents"); agents and the
        # playbook are each board's, in its settings.
        client.force_login(user)

        html = client.get(SIGNED_IN_PAGE).content.decode()

        assert re.search(r'<a href="/settings/connect-ai/"[^>]*>Connect AI</a>', html)
        assert '<a href="/agents/"' not in html and "playbook/" not in html

    def test_menu_groups_workspace_then_ai_then_the_account_with_boards_first(
        self, client: Client, user: User
    ) -> None:
        # K403.2 (request 469, default 2): Boards · Members · Teams · Reports |
        # Connect AI (K409.3: no Playbook; K418: Integrations are in each
        # board's settings) | Account settings.
        # Reports only for who reads it (an Owner here, K400.2).
        MembershipFactory.create(user=user, role=Role.OWNER)
        client.force_login(user)

        html = client.get(SIGNED_IN_PAGE).content.decode()

        assert _menu_items(html) == [
            "Boards",
            "Members",
            "Teams",
            "Reports",
            "|",
            "Connect AI",
            "|",
            "Account settings",
        ]
        assert '<a href="/settings/boards/"' in html

    def test_a_member_has_reports_after_teams(self, client: Client) -> None:
        """K410: every member reports, on the boards they open."""
        member = MembershipFactory.create(role=Role.MEMBER).user
        client.force_login(member)

        html = client.get(SIGNED_IN_PAGE).content.decode()

        assert _menu_items(html)[:5] == ["Boards", "Members", "Teams", "Reports", "|"]

    def test_boards_is_marked_on_the_boards_area(self, client: Client, user: User) -> None:
        MembershipFactory.create(user=user, role=Role.OWNER)
        client.force_login(user)

        html = client.get("/settings/boards/").content.decode()

        assert re.search(r'<a href="/settings/boards/" aria-current="page"[^>]*>Boards</a>', html)

    def test_menu_script_is_loaded(self, client: Client, user: User) -> None:
        client.force_login(user)

        html = client.get(SIGNED_IN_PAGE).content.decode()

        assert '<script src="/static/js/menu.js" defer></script>' in html

    def test_menu_without_email_omits_the_email_line(self, client: Client) -> None:
        client.force_login(UserFactory.create(first_name="Ana", last_name="Example", email=""))

        html = client.get(SIGNED_IN_PAGE).content.decode()

        assert 'class="truncate text-xs text-text-3"' not in html

    def test_login_page_header_has_no_menu(self, client: Client) -> None:
        html = client.get("/login/").content.decode()

        assert "data-menu" not in html
        assert "Sign out" not in html

    def test_signed_in_header_shows_the_person_avatar(self, client: Client) -> None:
        person = UserFactory.create(first_name="Ana", last_name="Example")
        client.force_login(person)

        html = client.get(SIGNED_IN_PAGE).content.decode()

        assert f'style="background-color: {avatar_color(person.pk)}"' in html
        assert ">AE</span>" in html


@pytest.mark.integration
class TestMenuScript:
    def test_static_url_serves_the_menu_script(self, client: Client) -> None:
        response = client.get("/static/js/menu.js")

        assert response.status_code == 200
        assert b'"Escape"' in response.getvalue()


def _hrefs(html: str, text: str) -> list[str]:
    """The href of every link whose text is `text`."""
    return re.findall(rf'<a [^>]*href="([^"]+)"[^>]*>\s*{re.escape(text)}\s*</a>', html)


def _region(html: str, opening: str, tag: str) -> str:
    """The element that starts with `opening` (e.g. '<section id="hero"'),
    up to its closing `tag`."""
    found = re.search(rf"{re.escape(opening)}.*?</{tag}>", html, flags=re.S)
    assert found is not None, opening
    return found.group(0)


def _home_regions(html: str) -> dict[str, str]:
    """The public home's parts that carry account calls (K244)."""
    return {
        "header": _region(html, "<header", "header"),
        "hero": _region(html, '<section id="hero"', "section"),
        "final": _region(html, '<section id="get-started"', "section"),
        "footer": _region(html, "<footer", "footer"),
    }


def _text(fragment: str) -> str:
    """A fragment's visible text, whitespace collapsed."""
    return " ".join(re.sub(r"<[^>]+>", " ", fragment).split())


def _meta(html: str, attribute: str, name: str) -> str:
    found = re.findall(rf'<meta {attribute}="{re.escape(name)}" content="([^"]*)">', html)
    assert len(found) == 1, (name, found)
    return unescape(found[0])


def _json_ld(html: str) -> Any:
    # Any: the parsed JSON-LD, nested dicts and lists.
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, flags=re.S)
    assert len(blocks) == 1
    return json.loads(blocks[0])


BASE = "https://symban.app"
DESCRIPTION = (
    "A shared kanban where AI agents connect over MCP, take cards, report progress and ask "
    "for your approval. You decide on the card. Free while in beta."
)
OG_TITLE = "Symban: your AI agents and your team on the same board"
OG_DESCRIPTION = (
    "A shared kanban where AI agents connect over MCP, take cards, report progress and ask "
    "for your approval. Free while in beta."
)
OG_IMAGE_ALT = "Symban board where an AI agent asks for approval on a card and a person answers"
OG_IMAGE = Path(__file__).parent / "static" / "core" / "home" / "symban-og.png"
TOUR_TEXT = (
    "Your AI agents are already working, but what is each one doing right now? People and AI "
    "agents on one board, each with their own card. Your agents run the work: they take the "
    "task, do it, and report back, like an agent saying the release notes are published. "
    "Stuck? It asks you. An agent asks to close twelve duplicate bugs, and you answer right on "
    "the card. Your team of people and agents, working together, with you in control."
)


@pytest.fixture
def public_base_url(settings: Any) -> str:
    settings.PUBLIC_BASE_URL = BASE
    return BASE


@pytest.mark.integration
@pytest.mark.django_db
class TestPublicHome:
    """K166.3: `/` is the public home for whoever is not signed in; K244: the
    v2 copy (G3) and the SEO checklist."""

    def test_anonymous_sees_the_public_home(self, client: Client) -> None:
        response = client.get("/")

        assert response.status_code == 200
        assert [t.name for t in response.templates][:2] == ["core/public_home.html", "base.html"]
        html = response.content.decode()
        assert "<title>Symban: kanban board for people and AI agents (MCP)</title>" in html

    def test_has_the_v2_outline_one_h1_and_an_h2_per_section(self, client: Client) -> None:
        html = client.get("/").content.decode()

        assert [_text(h) for h in re.findall(r"<h1\b.*?</h1>", html, flags=re.S)] == [
            "Your AI agents and your team on the same board."
        ]
        # K253 (layout v1, "Product first"): the four benefits come before
        # "How it works"; the words are the v2 copy's.
        assert [_text(h) for h in re.findall(r"<h2\b.*?</h2>", html, flags=re.S)] == [
            "Works with your MCP clients",
            "Know what every agent is doing",
            "They do the work, you make the call",
            "Plug in any MCP agent",
            "Rules and history on the board",
            "How it works",
            "Who it's for",
            "Built by humans and agents on Symban",
            "Questions",
            "Put your agents on the board",
        ]
        steps = _region(html, '<ol class="home-steps"', "ol")
        assert [_text(h) for h in re.findall(r"<h3\b.*?</h3>", steps, flags=re.S)] == [
            "Create your account.",
            "Connect your agents.",
            "Hand out cards, approve what needs you.",
        ]
        assert "For every team and any process" not in html

    def test_names_the_mcp_clients_and_others(self, client: Client) -> None:
        # K271: "connects via MCP to your AI tools", the five, then "and
        # others"; not "we tested these five".
        strip = _region(client.get("/").content.decode(), '<section id="mcp-clients"', "section")

        assert _text(_region(strip, '<p class="home-strip-lead"', "p")) == (
            "Connect from the tools you already use. Symban connects via MCP to your AI tools:"
        )
        clients = _region(strip, '<ul class="home-chips" aria-label="MCP clients"', "ul")
        assert re.findall(r'<li class="home-chip">([^<]+)</li>', clients) == [
            "Claude Code",
            "Cursor",
            "Claude.ai",
            "Grok Bot",
            "ChatGPT",
        ]
        assert _text(strip).endswith("ChatGPT and others.")
        assert "tested" not in _text(strip).lower()

    def test_shows_no_mcp_server_url_and_no_oauth(
        self, client: Client, public_base_url: str
    ) -> None:
        # K271: the visitor has no account yet, so no server address to copy;
        # OAuth is a detail the home does not need.
        html = client.get("/").content.decode()

        assert "/mcp" not in html
        assert "data-copy" not in html
        assert "oauth" not in html.lower()

    def test_names_every_team_and_any_process(self, client: Client) -> None:
        html = client.get("/").content.decode()

        teams = _region(html, '<ul class="home-chips" aria-label="Teams"', "ul")
        assert re.findall(r'<li class="home-chip">([^<]+)</li>', teams) == [
            "Development",
            "Product",
            "Finance",
            "Sales",
            "Operations",
            "Any process",
        ]

    def test_the_story_has_no_numbers_and_no_screenshot(self, client: Client) -> None:
        html = client.get("/").content.decode()
        story = _region(html, '<section id="built-by"', "section")

        assert "We build Symban on Symban." in _text(story)
        assert re.search(r"\d", _text(story)) is None
        assert "<img" not in story

    def test_the_hero_shows_an_example_board_that_never_calls_the_server(
        self, client: Client
    ) -> None:
        # K253: the board beside the title is a local mock (core/static/core/
        # landing.js moves its card): no link, form or htmx call in it.
        hero = _home_regions(client.get("/").content.decode())["hero"]

        board = _region(hero, "<div data-board", "section")
        assert 'aria-label="Example board: an agent asks for approval on a card"' in board
        assert "Can I close the 12 duplicate bugs?" in _text(board)
        assert re.findall(r"<button\b[^>]*data-approve[^>]*>\s*([^<]+?)\s*</button>", board) == [
            "Approve"
        ]
        for call in ("<a ", "<form", "hx-", "fetch("):
            assert call not in board, call
        # K271: no "Click Approve: the card moves to Done." line under the board.
        assert "home-hint" not in hero and "Click Approve" not in _text(hero)

    def test_how_it_works_draws_the_loop_between_you_the_board_and_agents(
        self, client: Client
    ) -> None:
        # K253: the loop diagram of the Design's v3, beside the three steps.
        html = client.get("/").content.decode()

        how = _region(html, '<section id="how-it-works"', "section")
        loop = _region(how, "<figure", "figure")
        assert [_text(f) for f in re.findall(r"<li\b[^>]*data-flow[^>]*>.*?</li>", loop, re.S)] == [
            "Agent take cards",
            "Agent show what they're doing",
            "Agent → you ask for your approval when the call is yours",
            "You You answer right on the card.",
        ]
        assert re.search(
            r'<button type="button"[^>]*data-loop-toggle[^>]*>\s*Pause\s*</button>', loop
        )

    def test_loads_the_landing_script(self, client: Client) -> None:
        html = client.get("/").content.decode()

        assert '<script src="/static/core/landing.js" defer></script>' in html
        assert client.get("/static/core/landing.js").status_code == 200

    def test_shows_the_tour_video_with_its_new_label(self, client: Client) -> None:
        """K187: the owner's own video, with sound, started by a click."""
        html = client.get("/").content.decode()

        video = re.search(r"<video\b([^>]*)>(.*?)</video>", html, flags=re.S)
        assert video is not None
        attrs, body = video.groups()
        assert set(re.findall(r"\b(controls|playsinline|autoplay|loop|muted)\b", attrs)) == {
            "controls",
            "playsinline",
        }
        assert 'id="tour"' in attrs
        assert 'preload="none"' in attrs
        assert 'width="1280" height="720"' in attrs
        assert re.search(r'poster="/static/core/home/symban-tour-poster\.webp"', attrs)
        assert re.findall(r'<source src="([^"]+)" type="([^"]+)"', body) == [
            ("/static/core/home/symban-tour.webm", "video/webm"),
            ("/static/core/home/symban-tour.mp4", "video/mp4"),
        ]
        assert (
            'aria-label="Symban 30-second tour: an AI agent asks to close twelve duplicate bugs '
            'and you approve it on the card"'
        ) in attrs
        assert "aria-describedby" not in attrs
        assert _hrefs(html, "Watch the 30-second tour") == ["#tour"]

    def test_the_video_carries_english_captions_instead_of_a_transcript(
        self, client: Client
    ) -> None:
        # K273: the tour text lives in a WebVTT track (the player's CC button),
        # after both sources, and the "Read the tour as text" <details> is gone.
        html = client.get("/").content.decode()

        video = re.search(r"<video\b[^>]*>(.*?)</video>", html, flags=re.S)
        assert video is not None
        assert re.search(
            r'<source [^>]*symban-tour\.mp4[^>]*>\s*<track kind="captions" srclang="en" '
            r'label="English" src="/static/core/home/symban-tour\.en\.vtt">\s*$',
            video.group(1),
        )
        assert "Read the tour as text" not in html and "home-transcript" not in html

    def test_the_captions_file_is_webvtt_with_the_whole_tour_text(self, client: Client) -> None:
        response = client.get("/static/core/home/symban-tour.en.vtt")

        assert response.status_code == 200
        assert response["Content-Type"].startswith("text/vtt")
        vtt = response.getvalue().decode()
        assert vtt.startswith("WEBVTT\n")
        cues = [block.splitlines() for block in vtt.split("\n\n")[1:] if block.strip()]
        timings = [lines[0] for lines in cues]
        assert all(re.fullmatch(r"\d\d:\d\d\.\d{3} --> \d\d:\d\d\.\d{3}", t) for t in timings)
        assert " ".join(" ".join(lines[1:]) for lines in cues) == TOUR_TEXT

    def test_signs_off_made_by_people_and_agents_with_the_x_contact(self, client: Client) -> None:
        footer = _home_regions(client.get("/").content.decode())["footer"]

        assert "Made by people and agents, for people and agents" in footer
        assert '<span class="text-accent" aria-hidden="true">♥</span>' in footer
        assert re.search(
            r'<a href="https://x\.com/Symban_app" rel="noopener">\s*Contact: @Symban_app on X\s*</a>',
            footer,
        )

    def test_footer_links_the_support_email_next_to_the_x_contact(self, client: Client) -> None:
        # K252: support@symban.app is a contact too, right after @Symban_app.
        footer = _home_regions(client.get("/").content.decode())["footer"]

        assert re.search(
            r"Contact: @Symban_app on X\s*</a>\s*"
            r'<a href="mailto:support@symban\.app">\s*Email: support@symban\.app\s*</a>',
            footer,
        )

    @pytest.mark.parametrize("signed_in", [False, True])
    def test_footer_links_the_terms_and_the_privacy_policy(
        self, client: Client, user: User, signed_in: bool
    ) -> None:
        # K245: for everyone, signed in or not.
        if signed_in:
            client.force_login(user)

        footer = _home_regions(client.get("/").content.decode())["footer"]

        assert _hrefs(footer, "Terms") == ["/terms/"]
        assert _hrefs(footer, "Privacy") == ["/privacy/"]

    def test_shows_no_prototype_specs(self, client: Client) -> None:
        html = client.get("/").content.decode()
        text = re.sub(r"<(script|style)\b.*?</\1>|<[^>]+>", " ", html, flags=re.S)

        for spec in (r"\b450\b", r"\d\s?ms\b", r"\b3\.2\b", "cubic-bezier", "email first"):
            assert re.search(spec, text) is None, spec

    def test_links_to_no_board_and_no_missing_page(self, client: Client, settings: Any) -> None:
        # Checklist item 12: the Demo board (/b/16/) is not public, and
        # /pricing, /docs, /about and /en do not exist (/terms and /privacy
        # do since K245).
        open_signup_settings(settings)

        html = client.get("/").content.decode()

        assert "/b/" not in html
        hrefs = re.findall(r'<a [^>]*href="([^"]+)"', html)
        internal = {h for h in hrefs if "//" not in h and not h.startswith("mailto:")}
        assert internal == {"/", "/login/", "/signup/", "#tour", "/terms/", "/privacy/"}

    def test_with_sign_up_open_offers_create_free_account(
        self, client: Client, settings: Any
    ) -> None:
        open_signup_settings(settings)

        regions = _home_regions(client.get("/").content.decode())

        for name in ("header", "hero", "final", "footer"):
            assert _hrefs(regions[name], "Create free account") == ["/signup/"], name
        assert _hrefs(regions["header"], "Sign in") == ["/login/"]
        assert _hrefs(regions["footer"], "Sign in") == ["/login/"]
        assert "Start with just your email. We send a link to confirm it" in regions["hero"]
        assert "Start with just your email." in regions["final"]
        for name in ("hero", "final"):
            assert "Free while in beta" in regions[name]
            assert "Sign in" not in regions[name], name

    def test_with_sign_up_off_offers_only_sign_in(self, client: Client, settings: Any) -> None:
        settings.SIGNUP_ENABLED = False

        html = client.get("/").content.decode()
        regions = _home_regions(html)

        assert "Create free account" not in html and "/signup/" not in html
        assert "Start with just your email" not in html
        assert _hrefs(regions["header"], "Sign in") == ["/login/"]
        assert "home-btn-primary" not in regions["hero"] + regions["final"]
        assert "Free while in beta" in regions["hero"] and "Free while in beta" in regions["final"]

    def test_signed_in_person_sees_the_site_with_go_to_your_boards(
        self, client: Client, settings: Any
    ) -> None:
        # K183: the site for everyone; signed in, one way into the app
        # instead of every "Sign in" and "Create free account".
        open_signup_settings(settings)
        workspace = WorkspaceFactory.create()
        person = MembershipFactory.create(workspace=workspace).user
        create_board.execute(workspace.id, BoardData(name="Ops"))
        client.force_login(person)

        response = client.get("/")

        assert response.status_code == 200
        assert response.templates[0].name == "core/public_home.html"
        html = response.content.decode()
        regions = _home_regions(html)
        for name in ("header", "hero", "final", "footer"):
            assert _hrefs(regions[name], "Go to your boards") == ["/boards/"], name
        assert "Sign in" not in html and "Create free account" not in html
        assert "/login/" not in html and "/signup/" not in html
        assert "Start with just your email" not in html
        assert "data-menu" not in html

    def test_anonymous_is_not_offered_go_to_your_boards(self, client: Client) -> None:
        assert "Go to your boards" not in client.get("/").content.decode()

    def test_the_site_logo_stays_on_the_site(self, client: Client, user: User) -> None:
        client.force_login(user)

        html = client.get("/").content.decode()

        assert '<a href="/" class="rounded-[var(--radius-sm)]" aria-label="Symban home">' in html

    def test_varies_on_the_session_cookie(self, client: Client, user: User) -> None:
        # Signed in and anonymous get another page at the same URL: a cache
        # must never hand "Go to your boards" to someone signed out.
        anonymous = client.get("/")
        client.force_login(user)
        signed_in = client.get("/")

        for response in (anonymous, signed_in):
            assert "Cookie" in response["Vary"]


@pytest.mark.integration
@pytest.mark.django_db
class TestPublicHomeSeo:
    """K244: checklist items 1 to 5 and 10 of the G3 landing (v2)."""

    def test_has_the_meta_description(self, client: Client) -> None:
        html = client.get("/").content.decode()

        assert _meta(html, "name", "description") == DESCRIPTION

    def test_has_the_open_graph_tags(self, client: Client, public_base_url: str) -> None:
        html = client.get("/").content.decode()

        og = {
            name: _meta(html, "property", name)
            for name in (
                "og:title",
                "og:description",
                "og:type",
                "og:url",
                "og:site_name",
                "og:locale",
                "og:image",
                "og:image:alt",
            )
        }
        assert og == {
            "og:title": OG_TITLE,
            "og:description": OG_DESCRIPTION,
            "og:type": "website",
            "og:url": "https://symban.app/",
            "og:site_name": "Symban",
            "og:locale": "en_US",
            "og:image": "https://symban.app/static/core/home/symban-og.png",
            "og:image:alt": OG_IMAGE_ALT,
        }

    def test_has_the_twitter_card_tags(self, client: Client, public_base_url: str) -> None:
        html = client.get("/").content.decode()

        twitter = {
            name: _meta(html, "name", name)
            for name in (
                "twitter:card",
                "twitter:title",
                "twitter:description",
                "twitter:image",
                "twitter:image:alt",
            )
        }
        assert twitter == {
            "twitter:card": "summary_large_image",
            "twitter:title": OG_TITLE,
            "twitter:description": OG_DESCRIPTION,
            "twitter:image": "https://symban.app/static/core/home/symban-og.png",
            "twitter:image:alt": OG_IMAGE_ALT,
        }

    def test_the_share_image_is_a_1200_by_630_png(self, client: Client) -> None:
        data = OG_IMAGE.read_bytes()

        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        width, height = struct.unpack(">II", data[16:24])
        assert (width, height) == (1200, 630)
        assert client.get("/static/core/home/symban-og.png").status_code == 200

    def test_the_canonical_ignores_the_query_string(
        self, client: Client, public_base_url: str
    ) -> None:
        html = client.get("/?utm_source=x").content.decode()

        assert re.findall(r'<link rel="canonical" href="([^"]+)">', html) == ["https://symban.app/"]

    def test_urls_come_from_the_public_base_url_not_the_host(
        self, client: Client, public_base_url: str, settings: Any
    ) -> None:
        # Not www: CanonicalHostMiddleware (K246) answers www with a 301.
        settings.ALLOWED_HOSTS = ["preview.symban.test"]

        html = client.get("/", HTTP_HOST="preview.symban.test").content.decode()

        assert "preview.symban.test" not in html
        assert '<link rel="canonical" href="https://symban.app/">' in html

    def test_json_ld_is_free_in_beta_with_no_price(
        self, client: Client, public_base_url: str
    ) -> None:
        html = client.get("/").content.decode()
        graph = _json_ld(html)

        assert graph["@context"] == "https://schema.org"
        app, faq = graph["@graph"]
        assert app == {
            "@type": "SoftwareApplication",
            "name": "Symban",
            "url": "https://symban.app/",
            "applicationCategory": "BusinessApplication",
            "operatingSystem": "Web",
            "description": (
                "A shared kanban board where AI agents connect over MCP, take cards, report "
                "progress and ask for human approval. Free while in beta."
            ),
            "isAccessibleForFree": True,
            "sameAs": ["https://x.com/Symban_app"],
            "publisher": {
                "@type": "Organization",
                "name": "Symban",
                "url": "https://symban.app/",
                "contactPoint": {
                    "@type": "ContactPoint",
                    "contactType": "customer support",
                    "email": "support@symban.app",
                },
            },
        }
        assert faq["@type"] == "FAQPage"
        for word in ("offers", "price", "priceCurrency", "aggregateRating", "review"):
            assert f'"{word}"' not in html, word

    def test_the_faq_on_the_page_matches_the_json_ld_word_for_word(
        self, client: Client, public_base_url: str
    ) -> None:
        html = client.get("/").content.decode()
        declared = [
            (q["name"], q["acceptedAnswer"]["text"])
            for q in _json_ld(html)["@graph"][1]["mainEntity"]
        ]

        questions = _region(html, '<section id="questions"', "section")
        # K253: an accordion, each question the <summary> of its <details>.
        shown = [
            (_text(q), _text(a))
            for q, a in re.findall(
                r"<details\b[^>]*>\s*<summary\b[^>]*>\s*<h3\b.*?>(.*?)</h3>\s*</summary>"
                r"\s*<p\b[^>]*>(.*?)</p>\s*</details>",
                questions,
                re.S,
            )
        ]
        assert shown == declared
        assert [q for q, _ in shown] == [
            "What is Symban?",
            "Which AI agents work with it?",
            "How do I connect an agent?",
            "Is Symban free?",
            "How do I sign up?",
            "Is it only for software teams?",
            "What happens when an agent needs a decision?",
        ]
        assert (
            "Which AI agents work with it?",
            "Any client that supports MCP: Claude Code, Cursor, Claude.ai, Grok Bot, ChatGPT "
            "and others.",
        ) in shown
        assert (
            "How do I connect an agent?",
            "Create your account, then add the Symban MCP server to your MCP client.",
        ) in shown


@pytest.mark.integration
@pytest.mark.django_db
class TestCanonicalOnAccountPages:
    """K244 item 5: sign-in and sign-up name themselves, without the query."""

    def test_login_is_self_canonical(self, client: Client, public_base_url: str) -> None:
        html = client.get("/login/?next=/boards/").content.decode()

        assert re.findall(r'<link rel="canonical" href="([^"]+)">', html) == [
            "https://symban.app/login/"
        ]

    def test_signup_is_self_canonical(self, client: Client, settings: Any) -> None:
        open_signup_settings(settings)
        settings.PUBLIC_BASE_URL = BASE

        html = client.get("/signup/?utm_source=x").content.decode()

        assert re.findall(r'<link rel="canonical" href="([^"]+)">', html) == [
            "https://symban.app/signup/"
        ]


@pytest.mark.integration
class TestRobotsAndSitemap:
    """K244 items 6 and 7: plain files for crawlers, public and without the
    database; the absolute URLs come from PUBLIC_BASE_URL."""

    def test_robots_allows_everything_and_names_the_sitemap(
        self, client: Client, public_base_url: str
    ) -> None:
        response = client.get("/robots.txt")

        assert response.status_code == 200
        assert response["Content-Type"] == "text/plain; charset=utf-8"
        assert response.content.decode() == (
            "User-agent: *\nAllow: /\n\nSitemap: https://symban.app/sitemap.xml\n"
        )

    def test_sitemap_lists_the_home_the_landings_and_the_legal_pages(
        self, client: Client, public_base_url: str
    ) -> None:
        response = client.get("/sitemap.xml")

        assert response.status_code == 200
        assert response["Content-Type"] == "application/xml; charset=utf-8"
        root = ElementTree.fromstring(response.content)
        namespace = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
        assert root.tag == f"{namespace}urlset"
        assert [loc.text for loc in root.iter(f"{namespace}loc")] == [
            "https://symban.app/",
            "https://symban.app/software-factory/",
            "https://symban.app/terms/",
            "https://symban.app/privacy/",
        ]

    @pytest.mark.parametrize("path", ["/robots.txt", "/sitemap.xml"])
    def test_reject_post(self, client: Client, path: str) -> None:
        assert client.post(path).status_code == 405

    @pytest.mark.django_db
    @pytest.mark.parametrize("path", ["/robots.txt", "/sitemap.xml"])
    def test_do_not_touch_the_database(
        self, client: Client, path: str, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        with django_assert_num_queries(0):
            assert client.get(path).status_code == 200


LEGAL_DIR = Path(__file__).parent / "templates" / "core" / "legal"
# sha256 of the texts the owner approved on K245 (request 238), the card's
# attachments K245-terms-mvp-en.md and K245-privacy-mvp-en.md, which still
# read "Last updated: [publication date]". Hashes of public texts, not
# secrets (hence the detect-secrets allowlist). The privacy text changed on
# K261 (request 259, option 4): "internal ids", and the names of workspaces,
# boards and agents in the analytics events. K90.1 (K90 acceptance criterion 6):
# Google Fonts left the providers, the font is served by Symban itself.
# K90.2: so did the Tailwind CDN, the CSS is built and served by Symban.
APPROVED_SHA256 = {
    "terms": "4e09175fd77ab75f3a31cbb3001fd64c39f0f30ebbd2bf0e2b70d6ee677f4c5d",  # pragma: allowlist secret
    "privacy": "c1ac6df48fc91e277cea6790144ea3fa43f31c205c068f757365e81466927c9c",  # pragma: allowlist secret
}
PUBLISHED_ON = {
    "terms": "Last updated: November 19, 2026",
    "privacy": "Last updated: November 27, 2026",
}


@pytest.mark.integration
@pytest.mark.django_db
class TestLegalPages:
    """K245: /terms/ and /privacy/ show the approved texts, public, with only
    the publication date filled in."""

    @pytest.mark.parametrize("name", ["terms", "privacy"])
    def test_the_source_is_the_approved_text_with_the_date(self, name: str) -> None:
        source = (LEGAL_DIR / f"{name}.md").read_text(encoding="utf-8")

        assert source.count(PUBLISHED_ON[name]) == 1
        approved = source.replace(PUBLISHED_ON[name], "Last updated: [publication date]")
        assert hashlib.sha256(approved.encode("utf-8")).hexdigest() == APPROVED_SHA256[name]

    @pytest.mark.parametrize(
        ("path", "title", "excerpts"),
        [
            (
                "/terms/",
                "Terms of Service",
                [
                    "<h2>1. The service</h2>",
                    "You must be at least 18 years old to use Symban.",
                    "We do not sell your content or use it to train AI models.",
                    "These terms are governed by the laws of Brazil.",
                ],
            ),
            (
                "/privacy/",
                "Privacy Policy",
                [
                    "<h2>2. Legal basis (LGPD)</h2>",
                    "<strong>Amplitude</strong>: usage analytics, as described above.",
                    "tied to internal ids for you and your workspace",
                    "The events also carry the names of your workspace, boards and agents.",
                    "<code>symban_did</code>",
                    "we reply within 15 days.",
                ],
            ),
        ],
    )
    def test_shows_the_text_to_anyone(
        self, client: Client, public_base_url: str, path: str, title: str, excerpts: list[str]
    ) -> None:
        response = client.get(path)

        html = response.content.decode()
        assert response.status_code == 200
        assert re.findall(r"<h1[^>]*>([^<]+)</h1>", html) == [title]
        assert f"<title>{title} · Symban</title>" in html
        assert PUBLISHED_ON[path.strip("/")] in html
        for excerpt in excerpts:
            assert excerpt in html, excerpt
        assert "[A CONFIRMAR]" not in html and "[publication date]" not in html
        assert re.findall(r'<link rel="canonical" href="([^"]+)">', html) == [f"{BASE}{path}"]
        assert _hrefs(html, "Symban") == ["/"]

    @pytest.mark.parametrize("path", ["/terms/", "/privacy/"])
    def test_cites_the_support_email_as_the_contact(
        self, client: Client, public_base_url: str, path: str
    ) -> None:
        # K252: the approved text already names support@symban.app.
        html = client.get(path).content.decode()

        assert "Questions" in html and "support@symban.app" in html

    @pytest.mark.parametrize("path", ["/terms", "/privacy"])
    def test_the_path_without_slash_redirects(self, client: Client, path: str) -> None:
        response = client.get(path)

        assert response.status_code == 301
        assert response["Location"] == f"{path}/"

    @pytest.mark.parametrize("path", ["/terms/", "/privacy/"])
    def test_reject_post(self, client: Client, path: str) -> None:
        assert client.post(path).status_code == 405


@pytest.mark.integration
@pytest.mark.django_db
class TestTheHeaderBrand:
    """K183: base.html's "Symban" is the app's home for whoever is signed in
    and the site for whoever is not: `/boards/` would only bounce an
    anonymous visitor back to `/login/`."""

    @pytest.mark.parametrize("path", ["/login/", "/signed-out/", "/password-reset/"])
    def test_anonymous_pages_link_back_to_the_site(self, client: Client, path: str) -> None:
        response = client.get(path)

        assert response.status_code == 200
        assert _hrefs(response.content.decode(), "Symban") == ["/"]

    def test_signed_in_pages_link_to_the_boards(self, client: Client, user: User) -> None:
        client.force_login(user)

        response = client.get(SIGNED_IN_PAGE)

        assert response.status_code == 200
        assert _hrefs(response.content.decode(), "Symban") == ["/boards/"]


@pytest.mark.integration
@pytest.mark.django_db
class TestTheBetaMark:
    """K255: "beta" under the logo in every header, beside the logo link and
    never inside it, nor in the <title> or the meta tags."""

    def test_the_site_header_shows_beta_under_the_logo(self, client: Client, settings: Any) -> None:
        open_signup_settings(settings)

        html = client.get("/").content.decode()

        assert_beta_beside_the_logo_link(html, "logo")

    @pytest.mark.parametrize("path", ["/login/", "/signup/", "/terms/", "/privacy/"])
    def test_public_pages_in_base_html_show_beta_under_the_name(
        self, client: Client, settings: Any, path: str
    ) -> None:
        open_signup_settings(settings)

        response = client.get(path)

        assert response.status_code == 200
        assert_beta_beside_the_logo_link(response.content.decode(), "text")

    def test_app_pages_in_base_html_show_beta_under_the_name(
        self, client: Client, user: User
    ) -> None:
        client.force_login(user)

        html = client.get(SIGNED_IN_PAGE).content.decode()

        assert_beta_beside_the_logo_link(html, "text")


@pytest.mark.unit
class TestTheAppLinksToItsOwnHome:
    """K183: inside the app, the logo, "Cancel" and every redirect go to
    `/boards/`. `core:home` is the public site: only the site links to it,
    base.html's header for an anonymous visitor (TestTheHeaderBrand) and the
    404 page's "Go to the home page" for an anonymous visitor (K214)."""

    def test_only_the_site_names_core_home(self) -> None:
        root = Path(__file__).resolve().parent.parent
        sources = [*root.glob("apps/**/*.html"), *root.glob("core/**/*.html")]
        sources += [
            path
            for path in [
                *root.glob("apps/**/*.py"),
                *root.glob("core/**/*.py"),
                *root.glob("config/**/*.py"),
            ]
            if not path.name.startswith("test_")
        ]

        naming = {str(p.relative_to(root)) for p in sources if "core:home" in p.read_text()}

        assert naming == {
            "core/templates/core/includes/site_header.html",
            "core/templates/base.html",
            "core/templates/404.html",
        }


@pytest.mark.unit
class TestTheOldOnboardingPageIsGone:
    """K189.3: the welcome assistant replaced the onboarding page of K149
    (one long page with every step). Nothing may still render, load, style
    or link to it."""

    LEFTOVERS = re.compile(r"core/home\.(html|js)|\b_onboarding\(|\bob-[a-z]")

    def test_its_files_are_deleted(self) -> None:
        root = Path(__file__).resolve().parent.parent

        assert not (root / "core/templates/core/home.html").exists()
        assert not (root / "core/static/core/home.js").exists()

    def test_no_source_names_it(self) -> None:
        root = Path(__file__).resolve().parent.parent
        sources = [
            path
            for pattern in ("**/*.py", "**/*.html", "**/*.js", "**/*.css")
            for folder in ("apps", "core", "config")
            for path in root.glob(f"{folder}/{pattern}")
            if not path.name.startswith("test_") and not path.name.endswith(".test.js")
        ]

        naming = {str(p.relative_to(root)) for p in sources if self.LEFTOVERS.search(p.read_text())}

        assert naming == set()


@pytest.mark.integration
class TestImagePolicy:
    """K361: a Mermaid label is HTML again, and HTML can hold an <img> that
    loads from elsewhere while the library draws. Every page of the app
    allows images only from the app itself (plus data: and blob:, which the
    library and the attachment viewer use); a view with its own policy
    (files, OAuth, public form) keeps it, as their own tests pin."""

    def test_a_page_of_the_app_allows_images_only_from_itself(
        self, client: Client, user: User
    ) -> None:
        client.force_login(user)

        response = client.get(SIGNED_IN_PAGE)

        assert response.status_code == 200
        assert response.get("Content-Security-Policy") == "img-src 'self' data: blob:"

    def test_the_public_site_too(self, client: Client) -> None:
        response = client.get("/login/")

        assert response.get("Content-Security-Policy") == "img-src 'self' data: blob:"

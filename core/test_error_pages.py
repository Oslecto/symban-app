"""K214.1: Symban's own error pages, rendered as production renders them
(DEBUG off, exceptions turned into responses instead of re-raised)."""

import re
from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.db import OperationalError, connection
from django.test import Client
from pytest_django import DjangoAssertNumQueries

from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory

TEST_PASSWORD = "correct-horse-battery-staple"  # pragma: allowlist secret


@pytest.fixture(autouse=True)
def production_errors(settings: Any) -> None:
    settings.DEBUG = False


def _client() -> Client:
    # The test client re-raises view exceptions by default; production turns
    # them into the error page, which is what these tests look at.
    return Client(raise_request_exception=False)


def _signed_in(user: User) -> Client:
    client = _client()
    client.force_login(user)
    return client


@pytest.fixture
def ana(db: None) -> User:
    user = UserFactory.create(username="ana", email="ana@example.com")
    MembershipFactory.create(user=user, workspace=WorkspaceFactory.create())
    return user


def _without_tokens(html: str) -> str:
    """The page minus what changes on every render (the CSRF token)."""
    return re.sub(r'name="csrfmiddlewaretoken" value="[^"]+"', "", html)


@pytest.mark.integration
class TestNotFound:
    def test_signed_in_offers_the_boards_and_another_account(self, ana: User) -> None:
        response = _signed_in(ana).get("/no-such-page/")

        html = response.content.decode()
        assert response.status_code == 404
        assert "<title>Page not found · Symban</title>" in html
        assert "Error 404" in html
        assert "We can't find that page" in html
        assert 'href="/boards/"' in html
        assert "Go to your boards" in html
        assert "Signed in as <b>ana@example.com</b>" in html
        # Signs out, then back to sign in, then back here.
        assert 'action="/logout/"' in html
        assert 'name="next" value="/login/?next=/no-such-page/"' in html
        assert "Use another account" in html

    def test_signed_out_offers_sign_in_back_to_the_same_url(self, db: None) -> None:
        response = _client().get("/no-such-page/?tab=1")

        html = response.content.decode()
        assert response.status_code == 404
        assert "We can't find that page" in html
        assert 'href="/login/?next=/no-such-page/%3Ftab%3D1"' in html
        assert "Sign in" in html
        assert 'href="/"' in html
        assert "Go to the home page" in html
        assert "Use another account" not in html

    def test_another_workspaces_board_looks_like_a_missing_one(self, ana: User) -> None:
        other = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret plans"))
        missing = other.id + 1000
        client = _signed_in(ana)

        foreign = client.get(f"/b/{other.id}/")
        absent = client.get(f"/b/{missing}/")

        assert foreign.status_code == absent.status_code == 404
        foreign_html = _without_tokens(foreign.content.decode()).replace(f"/b/{other.id}/", "/b/X/")
        absent_html = _without_tokens(absent.content.decode()).replace(f"/b/{missing}/", "/b/X/")
        assert foreign_html == absent_html
        assert "Secret plans" not in foreign_html


@pytest.mark.integration
class TestForbidden:
    def test_a_member_trying_an_owner_action_gets_the_403_page(self, db: None) -> None:
        workspace = WorkspaceFactory.create()
        owner = MembershipFactory.create(workspace=workspace, role=Role.OWNER).user
        member = MembershipFactory.create(workspace=workspace).user

        response = _signed_in(member).post(f"/members/{owner.pk}/role/", {"role": "member"})

        html = response.content.decode()
        assert response.status_code == 403
        assert "<title>Not allowed · Symban</title>" in html
        assert "You can't do that" in html
        assert "Ask a workspace owner if you need it." in html
        assert 'href="/boards/"' in html
        # The exception's own message never reaches the page.
        assert "Only owners can" not in html

    def test_an_expired_form_gets_the_csrf_page(self, db: None) -> None:
        response = Client(enforce_csrf_checks=True).post(
            "/login/", {"email": "ana@example.com", "password": TEST_PASSWORD}
        )

        html = response.content.decode()
        assert response.status_code == 403
        assert "<title>Form expired · Symban</title>" in html
        assert "This form expired" in html
        assert "Go back" in html
        assert 'href="/boards/"' in html
        assert "CSRF" not in html


@pytest.mark.integration
class TestBadRequest:
    def test_a_bad_host_gets_the_static_400_page_without_the_database(
        self, ana: User, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        # Signed in, so a page that read the user would query the session.
        client = _signed_in(ana)
        with django_assert_num_queries(0):
            response = client.get("/boards/", HTTP_HOST="evil.example")

        html = response.content.decode()
        assert response.status_code == 400
        assert "<title>Bad request · Symban</title>" in html
        assert "That request didn't work" in html
        assert 'href="/boards/"' in html
        assert "evil.example" not in html


def _database_down(*args: Any) -> Any:
    raise OperationalError("connection to server refused")


@pytest.mark.integration
class TestServerError:
    def test_renders_with_the_database_down(self, ana: User) -> None:
        # Signed in: the first thing the request does is read the session,
        # which fails, and the 500 page must render without it.
        client = _signed_in(ana)
        with connection.execute_wrapper(_database_down):
            response = client.get("/boards/")

        html = response.content.decode()
        assert response.status_code == 500
        assert '<html lang="en">' in html
        assert "<title>Something went wrong · Symban</title>" in html
        assert "Something went wrong on our side" in html
        assert "Try again" in html
        assert 'href="/boards/"' in html
        assert "connection to server refused" not in html
        assert "ana@example.com" not in html
        assert "cdn.tailwindcss.com" not in html


@pytest.mark.integration
class TestJsonEndpointsStayJson:
    def test_mcp_without_a_token_answers_json(self, db: None) -> None:
        response = _client().post("/mcp", data="{}", content_type="application/json")

        assert response.status_code == 401
        assert response["Content-Type"] == "application/json"
        assert "error" in response.json()

    def test_an_unknown_integration_hook_answers_json(self, db: None) -> None:
        response = _client().post("/hooks/nope/", data="{}", content_type="application/json")

        assert response.status_code == 404
        assert response["Content-Type"] == "application/json"
        assert "error" in response.json()


TEMPLATES = Path(__file__).parent / "templates"
STATIC_LAYOUT = TEMPLATES / "core" / "errors" / "static.html"
TOKENS_CSS = Path(__file__).parent / "static" / "css" / "tokens.css"


def _declarations(css: str, selector: str) -> dict[str, str]:
    block = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert block, f"{selector} block not found"
    pairs = (decl.split(":", 1) for decl in block.group(1).split(";") if decl.strip())
    return {name.strip(): value.strip() for name, value in pairs}


@pytest.mark.unit
class TestStaticLayout:
    @pytest.mark.parametrize("selector", [":root", ':root[data-theme="dark"]'])
    def test_inline_tokens_equal_the_shipped_ones(self, selector: str) -> None:
        inline = _declarations(STATIC_LAYOUT.read_text(), selector)
        shipped = _declarations(TOKENS_CSS.read_text(), selector)

        assert len(inline) > 10
        assert {name: shipped[name] for name in inline} == inline

    @pytest.mark.parametrize("page", ["400.html", "500.html", "403_csrf.html"])
    def test_reads_nothing_from_the_request_or_the_database(self, page: str) -> None:
        source = STATIC_LAYOUT.read_text().split("{% endcomment %}", 1)[1]
        source += (TEMPLATES / page).read_text()

        assert re.findall(r"\{%\s*(?:url|static|load|include)\b|\{\{|tailwind", source) == []

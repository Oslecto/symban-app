"""K90.2: base.html links the Tailwind CSS built by scripts/tailwind.py
instead of compiling it in the browser with the Play CDN. Every page extends
base.html, the public landing included."""

import re
from pathlib import Path

import pytest
from django.test import Client

from apps.boards.factories import BoardFactory, BoardMemberFactory, ColumnFactory
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, UserFactory

ROOT = Path(__file__).resolve().parent.parent
TAILWIND_TAG = '<link rel="stylesheet" href="/static/css/tailwind.css">'


def _head(html: str) -> str:
    return html.split("</head>", 1)[0]


def _board_page(client: Client) -> str:
    person = UserFactory.create(username="ana", email="ana@example.com")
    board = BoardFactory.create()
    MembershipFactory.create(user=person, workspace=board.workspace, role=Role.OWNER)
    BoardMemberFactory.create(board=board, person=person)
    ColumnFactory.create(board=board)
    client.force_login(person)
    response = client.get(f"/b/{board.pk}/", follow=True)
    assert response.status_code == 200
    return response.content.decode()


def _assert_built_css_only(html: str) -> None:
    head = _head(html)
    assert "cdn.tailwindcss.com" not in html
    assert "tailwind.config" not in html
    # Last in <head>, where the Play CDN appended its <style>: Tailwind's
    # rules keep winning over app.css and every page's extra_head, as before.
    last_tag = re.findall(r"<(?:link|script|style|meta)\b[^>]*>", head)[-1]
    assert last_tag == TAILWIND_TAG


@pytest.mark.integration
class TestBaseTemplateLinksTheBuiltCss:
    @pytest.mark.parametrize("path", ["/", "/login/"])
    def test_public_pages(self, client: Client, db: None, path: str) -> None:
        _assert_built_css_only(client.get(path).content.decode())

    def test_the_board(self, client: Client, db: None) -> None:
        _assert_built_css_only(_board_page(client))


@pytest.mark.unit
class TestConfig:
    def test_content_scans_every_file_that_can_hold_a_class(self) -> None:
        config = (ROOT / "tailwind.config.js").read_text()

        for glob in (
            '"./apps/*/templates/**/*.{html,md,txt}"',
            '"./core/templates/**/*.{html,md,txt}"',
            '"./apps/**/*.py"',
            '"./core/**/*.py"',
            '"./apps/*/static/**/*.js"',
            '"./core/static/**/*.js"',
        ):
            assert glob in config

    def test_the_generated_css_stays_out_of_git(self) -> None:
        ignored = (ROOT / ".gitignore").read_text().splitlines()

        assert "core/static/css/tailwind.css" in ignored

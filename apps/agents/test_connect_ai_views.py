"""K409.3: "AI & agents" became Connect AI, the workspace's own page: no
nav of its own (agents and the playbook are each board's, in its
settings), and the account menu has Connect AI in place of "AI & agents"
and Playbook. The old address answers 301."""

import re

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.boards.factories import BoardFactory
from apps.workspaces.factories import MembershipFactory

CONNECT = "/settings/connect-ai/"


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=BoardFactory.create().workspace).user


def _menu(page: str) -> list[tuple[str, str | None]]:
    """The account menu's links: (text, aria-current or None)."""
    start = page.index('<details id="account-menu"')
    menu = page[start : page.index("</details>", start)]
    found = re.findall(r'<a href="[^"]+"( aria-current="page")?[^>]*>([^<]+)</a>', menu)
    return [(text.strip(), "page" if current else None) for current, text in found]


@pytest.mark.integration
@pytest.mark.django_db
class TestConnectAi:
    def test_is_the_workspace_s_page_without_the_ai_nav(self, client: Client, person: User) -> None:
        client.force_login(person)

        response = client.get(CONNECT)

        assert response.status_code == 200
        page = response.content.decode()
        assert "<title>Connect AI · Settings · Symban</title>" in page
        assert 'aria-label="AI and agents"' not in page
        assert 'id="connect-wizard"' in page

    def test_the_old_address_moved(self, client: Client, person: User) -> None:
        client.force_login(person)

        response = client.get("/agents/connect/")

        assert (response.status_code, response["Location"]) == (301, CONNECT)

    def test_the_account_menu_has_connect_ai_marked_and_no_playbook(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        menu = _menu(client.get(CONNECT).content.decode())

        assert ("Connect AI", "page") in menu
        texts = [text for text, _ in menu]
        assert "Playbook" not in texts and "AI &amp; agents" not in texts

    def test_elsewhere_connect_ai_is_not_marked(self, client: Client, person: User) -> None:
        client.force_login(person)

        menu = _menu(client.get("/settings/boards/").content.decode())

        assert ("Connect AI", None) in menu

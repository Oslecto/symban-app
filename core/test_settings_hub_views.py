"""K419 (K409.5): the workspace's "Settings" hub. Boards, Members, Teams,
Connect AI and Account settings share one shell: a nav (from md up) that marks
the current page, a breadcrumb that starts at "Settings", an index page that is
the hub's home on a phone and a way back to it on each page. The old addresses
answer 301. Reports stays outside the hub and only shares the header."""

import re

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, TeamFactory, WorkspaceFactory

BACK = "\u2039"  # the chevron the page draws, as ruff wants it
PAGES = {
    "/settings/boards/": "Boards",
    "/settings/members/": "Members",
    "/settings/teams/": "Teams",
    "/settings/connect-ai/": "Connect AI",
    "/settings/account/": "Account settings",
}


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create(), role=Role.OWNER).user


def _get(client: Client, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200
    return response.content.decode()


def _between(page: str, start_marker: str) -> str:
    start = page.index(start_marker)
    return page[start : page.index("</nav>", start)]


def _links(html: str) -> list[tuple[str, str]]:
    return re.findall(r'<a href="([^"]+)"[^>]*>([^<]+)</a>', html)


@pytest.mark.integration
@pytest.mark.django_db
class TestIndex:
    def test_lists_every_page_of_the_hub_under_workspace_and_you(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        page = _get(client, "/settings/")

        start = page.index('<ul aria-label="Workspace settings"')
        workspace = page[start : page.index("</ul>", start)]
        start = page.index('<ul aria-label="Your settings"')
        you = page[start : page.index("</ul>", start)]
        titles = r'<a href="([^"]+)"[^>]*><span[^>]*><b[^>]*>([^<]+)</b>'
        assert re.findall(titles, workspace) == list(PAGES.items())[:4]
        assert re.findall(titles, you) == [("/settings/account/", "Account settings")]
        assert "<title>Settings · Symban</title>" in page
        assert (
            '<h1 class="text-xl font-semibold tracking-[-0.02em] text-text">Settings</h1>' in page
        )

    def test_the_breadcrumb_is_settings_alone(self, client: Client, person: User) -> None:
        client.force_login(person)

        crumbs = _between(_get(client, "/settings/"), '<nav aria-label="Breadcrumb"')

        assert _links(crumbs) == []
        assert (
            '<span aria-current="page" class="truncate font-semibold text-text">Settings</span>'
            in crumbs
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestShell:
    @pytest.mark.parametrize(("path", "title"), PAGES.items())
    def test_the_nav_marks_the_current_page(
        self, client: Client, person: User, path: str, title: str
    ) -> None:
        client.force_login(person)

        page = _get(client, path)

        nav = _between(page, '<nav aria-label="Settings"')
        assert _links(nav) == list(PAGES.items())
        current = re.findall(r'<a href="([^"]+)"[^>]*aria-current="page"[^>]*>([^<]+)</a>', nav)
        assert current == [(path, title)]
        assert f"<title>{title} · Settings · Symban</title>" in page

    @pytest.mark.parametrize(("path", "title"), PAGES.items())
    def test_the_breadcrumb_starts_at_settings(
        self, client: Client, person: User, path: str, title: str
    ) -> None:
        client.force_login(person)

        crumbs = _between(_get(client, path), '<nav aria-label="Breadcrumb"')

        assert _links(crumbs) == [("/settings/", "Settings")]
        assert (
            f'<span aria-current="page" class="truncate font-semibold text-text">{title}</span>'
            in crumbs
        )

    @pytest.mark.parametrize("path", PAGES)
    def test_on_a_phone_each_page_goes_back_to_the_index(
        self, client: Client, person: User, path: str
    ) -> None:
        client.force_login(person)

        page = _get(client, path)

        assert re.search(
            rf'<a href="/settings/" class="[^"]*md:hidden[^"]*">{BACK} Settings</a>', page
        )

    def test_a_team_is_a_page_under_teams(self, client: Client, person: User) -> None:
        team = TeamFactory.create(workspace_id=person.membership.workspace_id, name="Ops")
        client.force_login(person)

        page = _get(client, f"/settings/teams/{team.pk}/")

        nav = _between(page, '<nav aria-label="Settings"')
        assert re.findall(r'<a href="([^"]+)"[^>]*aria-current="true"[^>]*>([^<]+)</a>', nav) == [
            ("/settings/teams/", "Teams")
        ]
        crumbs = _between(page, '<nav aria-label="Breadcrumb"')
        assert _links(crumbs) == [("/settings/", "Settings"), ("/settings/teams/", "Teams")]
        assert (
            '<span aria-current="page" class="truncate font-semibold text-text">Ops</span>'
            in crumbs
        )
        assert re.search(
            rf'<a href="/settings/teams/" class="[^"]*md:hidden[^"]*">{BACK} Teams</a>', page
        )

    def test_teams_is_the_list_not_its_first_team(self, client: Client, person: User) -> None:
        TeamFactory.create(workspace_id=person.membership.workspace_id, name="Ops")
        client.force_login(person)

        page = _get(client, "/settings/teams/")

        nav = _between(page, '<nav aria-label="Settings"')
        assert re.findall(r'<a href="([^"]+)"[^>]*aria-current="([^"]+)"', nav) == [
            ("/settings/teams/", "page")
        ]
        crumbs = _between(page, '<nav aria-label="Breadcrumb"')
        assert _links(crumbs) == [("/settings/", "Settings")]
        assert "<title>Teams · Settings · Symban</title>" in page


@pytest.mark.integration
@pytest.mark.django_db
class TestOldAddresses:
    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ("/boards/manage/", "/settings/boards/"),
            ("/boards/manage/?tab=archived&q=sa", "/settings/boards/?tab=archived&q=sa"),
            ("/members/", "/settings/members/"),
            ("/teams/", "/settings/teams/"),
        ],
    )
    def test_move_permanently(self, client: Client, person: User, old: str, new: str) -> None:
        client.force_login(person)

        response = client.get(old)

        assert (response.status_code, response["Location"]) == (301, new)

    def test_a_team_moves_permanently(self, client: Client, person: User) -> None:
        team = TeamFactory.create(workspace_id=person.membership.workspace_id)
        client.force_login(person)

        response = client.get(f"/teams/{team.pk}/")

        assert (response.status_code, response["Location"]) == (301, f"/settings/teams/{team.pk}/")


@pytest.mark.integration
@pytest.mark.django_db
class TestOutsideTheHub:
    def test_a_board_s_settings_breadcrumb_starts_at_settings(
        self, client: Client, person: User
    ) -> None:
        board = create_board.execute(person.membership.workspace_id, BoardData(name="Sales"))
        client.force_login(person)

        crumbs = _between(_get(client, f"/b/{board.id}/settings/"), '<nav aria-label="Breadcrumb"')

        assert _links(crumbs)[:2] == [("/settings/", "Settings"), ("/settings/boards/", "Boards")]

    def test_reports_shares_the_header_but_not_the_nav(self, client: Client, person: User) -> None:
        client.force_login(person)

        page = _get(client, "/reports/")

        crumbs = _between(page, '<nav aria-label="Breadcrumb"')
        assert _links(crumbs) == []
        assert (
            '<span aria-current="page" class="truncate font-semibold text-text">Reports</span>'
            in crumbs
        )
        assert '<nav aria-label="Settings"' not in page

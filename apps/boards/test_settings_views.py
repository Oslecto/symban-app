"""K409.1: a board's settings section. Its own sub-nav (General, Access,
Card fields) and a way back to Boards, a breadcrumb on wide screens, an index page
that is the section's home on a phone, and 301s from the old addresses.
The pages call the same use cases as before, so MCP parity is unchanged."""

import re

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.boards._access_helpers import squad, team
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.card_fields import FieldInput
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, set_board_fields, set_board_visibility
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

SECTIONS = {"general": "General", "access": "Access", "fields": "Card fields"}
BACK, NEXT = "\u2039", "\u203a"  # the chevrons the page draws, as ruff wants them


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


@pytest.fixture
def board_id(person: User) -> int:
    return create_board.execute(person.membership.workspace_id, BoardData(name="Sales")).id


def _get(client: Client, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200
    return response.content.decode()


def _nav(page: str) -> str:
    start = page.index('<nav aria-label="Settings of Sales"')
    return page[start : page.index("</nav>", start)]


def _crumbs(page: str) -> str:
    start = page.index('<nav aria-label="Breadcrumb"')
    return page[start : page.index("</nav>", start)]


@pytest.mark.integration
@pytest.mark.django_db
class TestIndex:
    def test_lists_the_sections_with_what_each_holds(
        self, client: Client, person: User, board_id: int
    ) -> None:
        set_board_fields.execute(
            person.membership.workspace_id,
            board_id,
            [FieldInput(name="Due", type="date"), FieldInput(name="Risk", type="text")],
        )
        client.force_login(person)

        page = _get(client, f"/b/{board_id}/settings/")

        assert "<title>Sales settings · Symban</title>" in page
        assert re.search(r"<h1[^>]*>Sales settings</h1>", page)
        listed = page[page.index('<ul aria-label="Sections"') :]
        text = " ".join(re.sub(r"<[^>]+>", " ", listed[: listed.index("</ul>")]).split())
        assert text == (
            f"General Name, watch URL, archive {NEXT} "
            f"Access Everyone in the workspace {NEXT} "
            f"Card fields 2 fields {NEXT} "
            f"Agents No agents yet {NEXT} "
            f"Playbook No playbook yet {NEXT} "
            f"Keep it running Default message {NEXT} "
            f"Integrations None yet {NEXT}"
        )
        for slug in SECTIONS:
            assert f'href="/b/{board_id}/settings/{slug}/"' in listed

    def test_on_a_phone_it_goes_back_to_boards(
        self, client: Client, person: User, board_id: int
    ) -> None:
        client.force_login(person)

        page = _get(client, f"/b/{board_id}/settings/")

        assert re.search(
            rf'<a href="/settings/boards/" class="[^"]*md:hidden[^"]*">{BACK} Boards</a>', page
        )
        assert re.search(rf'<a href="/b/{board_id}-sales/"[^>]*>Open board</a>', page)

    def test_says_who_opens_a_private_or_a_team_board(self) -> None:
        t = team(BoardVisibility.PRIVATE)
        client = Client()
        client.force_login(User.objects.get(pk=t.creator))

        assert "Private" in _get(client, f"/b/{t.board_id}/settings/")

        growth = squad(t)
        set_board_visibility.execute(
            t.workspace_id,
            t.board_id,
            BoardVisibility.TEAM,
            team_id=growth.team_id,
            actor=t.as_(t.owner),
        )

        assert "Team · Growth" in _get(client, f"/b/{t.board_id}/settings/")

    def test_a_board_without_fields_says_so(
        self, client: Client, person: User, board_id: int
    ) -> None:
        client.force_login(person)

        page = _get(client, f"/b/{board_id}/settings/")

        assert "No fields" in page

    def test_how_this_board_works_is_gone(
        self, client: Client, person: User, board_id: int
    ) -> None:
        client.force_login(person)

        for path in ("", "general/"):
            assert "How this board works" not in _get(client, f"/b/{board_id}/settings/{path}")

    def test_only_get(self, client: Client, person: User, board_id: int) -> None:
        client.force_login(person)

        assert client.post(f"/b/{board_id}/settings/", {"name": "x"}).status_code == 405

    def test_a_board_of_another_workspace_is_404(self, client: Client, person: User) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))
        client.force_login(person)

        for path in ("", "general/", "access/", "fields/"):
            assert client.get(f"/b/{theirs.id}/settings/{path}").status_code == 404


@pytest.mark.integration
@pytest.mark.django_db
class TestShell:
    @pytest.mark.parametrize(("slug", "title"), SECTIONS.items())
    def test_the_sub_nav_marks_the_current_section(
        self, client: Client, person: User, board_id: int, slug: str, title: str
    ) -> None:
        client.force_login(person)

        page = _get(client, f"/b/{board_id}/settings/{slug}/")

        nav = _nav(page)
        assert '<a href="/settings/boards/"' in nav
        current = re.findall(r'<a href="([^"]+)"[^>]*aria-current="page"[^>]*>([^<]+)</a>', nav)
        assert current == [(f"/b/{board_id}/settings/{slug}/", title)]
        assert f"<title>{title} · Sales settings · Symban</title>" in page

    @pytest.mark.parametrize(("slug", "title"), SECTIONS.items())
    def test_the_breadcrumb_leads_back_to_boards_and_the_board_s_settings(
        self, client: Client, person: User, board_id: int, slug: str, title: str
    ) -> None:
        client.force_login(person)

        crumbs = _crumbs(_get(client, f"/b/{board_id}/settings/{slug}/"))

        links = re.findall(r'<a href="([^"]+)"[^>]*>([^<]+)</a>', crumbs)
        assert links == [
            ("/settings/", "Settings"),  # K419: the workspace's Settings hub
            ("/settings/boards/", "Boards"),
            (f"/b/{board_id}/settings/", "Sales"),
        ]
        assert '<span aria-current="page"' in crumbs and f">{title}</span>" in crumbs

    @pytest.mark.parametrize("slug", SECTIONS)
    def test_on_a_phone_each_section_goes_back_to_the_index(
        self, client: Client, person: User, board_id: int, slug: str
    ) -> None:
        client.force_login(person)

        page = _get(client, f"/b/{board_id}/settings/{slug}/")

        assert re.search(
            rf'<a href="/b/{board_id}/settings/" class="[^"]*md:hidden[^"]*">{BACK} Sales settings</a>',
            page,
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestOldAddresses:
    @pytest.mark.parametrize(
        ("old", "new"),
        [("access/", "settings/access/"), ("rename/", "settings/general/")],
    )
    def test_moved_permanently(
        self, client: Client, person: User, board_id: int, old: str, new: str
    ) -> None:
        client.force_login(person)

        response = client.get(f"/b/{board_id}/{old}")

        assert (response.status_code, response["Location"]) == (301, f"/b/{board_id}/{new}")


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardsListEntry:
    def test_each_active_row_has_a_settings_button(
        self, client: Client, person: User, board_id: int
    ) -> None:
        client.force_login(person)

        page = _get(client, "/settings/boards/")

        assert re.search(
            rf'<a href="/b/{board_id}/settings/" aria-label="Settings of Sales"[^>]*>Settings</a>',
            page,
        )

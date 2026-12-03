"""K418 (K409.4): a board's Integrations in its settings, in place of the
workspace's Integrations area (K140). The list leads to each integration's
page, under the board; On/Off stays one click on the row. The pages call
the same use cases as the MCP tools (create_integration,
set_integration_enabled, update_integration...), so parity is unchanged.
/integrations/<id>/ answers 301; /integrations/ answers 302, since where
it goes depends on who asks."""

import re

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.boards.factories import BoardFactory, ColumnFactory
from apps.boards.models import Board, Column
from apps.integrations._delivery_helpers import on_integration
from apps.integrations.factories import IntegrationFactory
from apps.integrations.models import Integration
from apps.workspaces.factories import MembershipFactory
from core.last_board import LAST_BOARD_SESSION_KEY

NEXT = "\u203a"  # the breadcrumb's chevron, as ruff wants it


@pytest.fixture
def column(db: None) -> Column:
    return ColumnFactory.create(board=BoardFactory.create(name="Sales"), name="Backlog")


@pytest.fixture
def board(column: Column) -> Board:
    return column.board


@pytest.fixture
def person(board: Board) -> User:
    return MembershipFactory.create(workspace=board.workspace).user


@pytest.fixture
def client_in(client: Client, person: User) -> Client:
    client.force_login(person)
    return client


@pytest.fixture
def hook(column: Column) -> Integration:
    return on_integration(column=column, name="Bug hook")


def _get(client: Client, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200, response.status_code
    return response.content.decode()


def _list(board: Board) -> str:
    return f"/b/{board.id}/settings/integrations/"


def _page(integration: Integration) -> str:
    return f"/b/{integration.board_id}/settings/integrations/{integration.id}/"


def _nav(page: str) -> str:
    start = page.index('<nav aria-label="Settings of Sales"')
    return page[start : page.index("</nav>", start)]


def _crumbs(page: str) -> list[str]:
    start = page.index('<nav aria-label="Breadcrumb"')
    nav = page[start : page.index("</nav>", start)]
    steps = [" ".join(text.split()) for text in re.findall(r">([^<>]+)</(?:a|span)>", nav)]
    return [step for step in steps if step != NEXT]


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardIntegrations:
    def test_lists_only_the_board_s_integrations_each_a_link_to_its_page(
        self, client_in: Client, board: Board, hook: Integration
    ) -> None:
        elsewhere = IntegrationFactory.create(
            column=ColumnFactory.create(board=BoardFactory.create(workspace=board.workspace)),
            name="Elsewhere",
        )

        page = _get(client_in, _list(board))

        assert re.search(r'<a href="/b/\d+/settings/integrations/" aria-current="page"', _nav(page))
        assert _crumbs(page) == ["Settings", "Boards", "Sales", "Integrations"]
        assert f'href="{_page(hook)}"' in page
        assert "Bug hook" in page
        assert elsewhere.name not in page

    def test_on_off_is_one_click_on_the_row_and_comes_back_to_the_list(
        self, client_in: Client, board: Board, hook: Integration
    ) -> None:
        page = _get(client_in, _list(board))
        row = re.search(rf'data-integration-row="{hook.id}".*?</li>', page, re.S)
        assert row is not None
        assert f'action="/integrations/{hook.id}/enabled/"' in row.group(0)
        assert 'name="enabled" value="0"' in row.group(0)
        assert "Turn off" in row.group(0)

        response = client_in.post(
            f"/integrations/{hook.id}/enabled/", {"enabled": "0", "view": "list"}
        )

        assert (response.status_code, response["Location"]) == (302, _list(board))
        hook.refresh_from_db()
        assert hook.enabled is False

    def test_turning_off_from_its_page_stays_on_its_page(
        self, client_in: Client, hook: Integration
    ) -> None:
        response = client_in.post(f"/integrations/{hook.id}/enabled/", {"enabled": "0"})

        assert (response.status_code, response["Location"]) == (302, _page(hook))

    def test_an_empty_board_says_what_an_integration_is(
        self, client_in: Client, board: Board
    ) -> None:
        page = _get(client_in, _list(board))

        assert "No integrations on Sales yet." in page

    def test_new_integration_offers_only_the_board_s_columns_and_opens_it(
        self, client_in: Client, board: Board, column: Column
    ) -> None:
        other = ColumnFactory.create(board=BoardFactory.create(workspace=board.workspace))
        page = _get(client_in, f"{_list(board)}?new=1")
        assert re.search(r'<dialog id="new-integration-dialog"[^>]*\sopen', page)
        assert f'<option value="{column.id}"' in page
        assert f'<option value="{other.id}"' not in page

        response = client_in.post(
            _list(board), {"preset": "sentry", "name": "Sentry", "column_id": column.id}
        )

        created = Integration.objects.get(board=board)
        assert (response.status_code, response["Location"]) == (
            302,
            f"{_page(created)}?tab=connect",
        )

    def test_a_column_of_another_board_is_refused(self, client_in: Client, board: Board) -> None:
        other = ColumnFactory.create(board=BoardFactory.create(workspace=board.workspace))

        response = client_in.post(
            _list(board), {"preset": "generic_json", "name": "Hook", "column_id": other.id}
        )

        assert response.status_code == 422
        assert not Integration.objects.exists()

    def test_a_board_of_another_workspace_is_404(self, client_in: Client) -> None:
        theirs = BoardFactory.create()

        assert client_in.get(_list(theirs)).status_code == 404


@pytest.mark.integration
@pytest.mark.django_db
class TestIntegrationPage:
    def test_sits_under_integrations_in_the_board_s_settings(
        self, client_in: Client, hook: Integration
    ) -> None:
        page = _get(client_in, f"{_page(hook)}?tab=mapping")

        assert re.search(r'<a href="/b/\d+/settings/integrations/" aria-current="true"', _nav(page))
        assert _crumbs(page) == ["Settings", "Boards", "Sales", "Integrations", "Bug hook"]
        assert f'href="{_page(hook)}?tab=rules"' in page

    def test_an_integration_of_another_board_is_404(
        self, client_in: Client, board: Board, hook: Integration
    ) -> None:
        other = BoardFactory.create(workspace=board.workspace)

        response = client_in.get(f"/b/{other.id}/settings/integrations/{hook.id}/")

        assert response.status_code == 404

    def test_saving_comes_back_to_the_page(self, client_in: Client, hook: Integration) -> None:
        response = client_in.post(
            f"/integrations/{hook.id}/rename/", {"name": "Renamed", "tab": "rules"}
        )

        assert (response.status_code, response["Location"]) == (302, f"{_page(hook)}?tab=rules")


@pytest.mark.integration
@pytest.mark.django_db
class TestOldAddresses:
    def test_an_integration_moved_under_its_board(
        self, client_in: Client, hook: Integration
    ) -> None:
        response = client_in.get(f"/integrations/{hook.id}/?tab=mapping")

        assert (response.status_code, response["Location"]) == (
            301,
            f"{_page(hook)}?tab=mapping",
        )

    def test_an_integration_out_of_reach_is_404_not_a_redirect(
        self, client_in: Client, board: Board
    ) -> None:
        private = BoardFactory.create(workspace=board.workspace, visibility="private")
        theirs = IntegrationFactory.create(column=ColumnFactory.create(board=private))

        response = client_in.get(f"/integrations/{theirs.id}/")

        assert response.status_code == 404

    def test_the_list_opens_the_board_asked_for(self, client_in: Client, board: Board) -> None:
        other = BoardFactory.create(workspace=board.workspace)

        response = client_in.get(f"/integrations/?board={other.id}&new=1")

        assert (response.status_code, response["Location"]) == (302, f"{_list(other)}?new=1")

    def test_else_the_board_last_opened(self, client_in: Client, board: Board) -> None:
        other = BoardFactory.create(workspace=board.workspace)
        session = client_in.session
        session[LAST_BOARD_SESSION_KEY] = other.id
        session.save()

        assert client_in.get("/integrations/")["Location"] == _list(other)

    @pytest.mark.parametrize("query", ["", "?board=999999", "?board=²"])
    def test_else_the_first_board(self, client_in: Client, board: Board, query: str) -> None:
        response = client_in.get(f"/integrations/{query}")

        assert (response.status_code, response["Location"]) == (302, _list(board))

    def test_never_a_board_out_of_reach(self, client_in: Client, board: Board) -> None:
        private = BoardFactory.create(workspace=board.workspace, visibility="private")

        response = client_in.get(f"/integrations/?board={private.id}")

        assert response["Location"] == _list(board)

    def test_without_a_board_goes_to_my_boards(self, client: Client) -> None:
        client.force_login(MembershipFactory.create().user)

        response = client.get("/integrations/")

        assert (response.status_code, response["Location"]) == (302, "/boards/")


@pytest.mark.integration
@pytest.mark.django_db
class TestWayIn:
    def test_the_settings_index_lists_the_board_s_integrations(
        self, client_in: Client, board: Board, hook: Integration
    ) -> None:
        page = _get(client_in, f"/b/{board.id}/settings/")

        listed = page[page.index('<ul aria-label="Sections"') :]
        assert f'href="{_list(board)}"' in listed
        assert "Bug hook" in listed

    def test_the_account_menu_has_no_integrations(self, client_in: Client, board: Board) -> None:
        page = _get(client_in, f"/b/{board.id}/settings/")

        assert 'href="/integrations/"' not in page

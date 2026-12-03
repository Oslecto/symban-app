"""K409.3: a board's playbook is a page of the board's settings (Boards,
Settings, Playbook), no longer under "AI & agents". The pages call the
same use cases as the MCP tools (get_playbook, update_playbook, ...); the
old addresses answer 301, except /playbook/: its target depends on the
Referer and the person, so it answers 302 (K425)."""

import re

import pytest
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.boards.factories import BoardFactory
from apps.boards.models import Board
from apps.playbooks.usecases import update_playbook
from apps.workspaces.factories import MembershipFactory

NEXT = "\u203a"  # the breadcrumb's chevron, as ruff wants it


@pytest.fixture
def board(db: None) -> Board:
    return BoardFactory.create(name="Sales")


@pytest.fixture
def client_in(client: Client, board: Board) -> Client:
    client.force_login(MembershipFactory.create(workspace=board.workspace).user)
    return client


def _playbook(board: Board) -> str:
    return f"/b/{board.id}/settings/playbook/"


def _get(client: Client, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200, response.status_code
    return response.content.decode()


def _nav_current(page: str) -> list[tuple[str, str]]:
    start = page.index('<nav aria-label="Settings of Sales"')
    nav = page[start : page.index("</nav>", start)]
    return re.findall(r'<a href="([^"]+)" aria-current="(page|true)"', nav)


def _crumbs(page: str) -> list[str]:
    start = page.index('<nav aria-label="Breadcrumb"')
    nav = page[start : page.index("</nav>", start)]
    steps = [" ".join(text.split()) for text in re.findall(r">([^<>]+)</(?:a|span)>", nav)]
    return [step for step in steps if step != NEXT]


def _write(board: Board, *texts: str) -> None:
    for version, text in enumerate(texts):
        update_playbook.execute(
            board.workspace_id,
            text,
            base_version=version,
            actor=Actor.person(MembershipFactory.create(workspace=board.workspace).user_id),
            board_id=board.id,
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestPlaybookInTheBoardSettings:
    def test_the_read_page_is_the_section_s_playbook(self, client_in: Client, board: Board) -> None:
        _write(board, "# Rules\n- **one**")

        page = _get(client_in, _playbook(board))

        assert "<strong>one</strong>" in page
        assert _nav_current(page) == [(_playbook(board), "page")]
        assert _crumbs(page) == ["Settings", "Boards", "Sales", "Playbook"]
        assert f'href="{_playbook(board)}edit/"' in page
        assert 'aria-label="AI and agents"' not in page
        assert 'id="playbook-board"' not in page  # the board filter went with the shell

    @pytest.mark.parametrize(
        ("path", "crumbs"),
        [("edit/", ["Playbook", "Edit"]), ("history/", ["Playbook", "History"])],
    )
    def test_its_pages_sit_under_it(
        self, client_in: Client, board: Board, path: str, crumbs: list[str]
    ) -> None:
        _write(board, "v1")

        page = _get(client_in, f"{_playbook(board)}{path}")

        assert _nav_current(page) == [(_playbook(board), "true")]
        assert _crumbs(page) == ["Settings", "Boards", "Sales", *crumbs]

    def test_saving_comes_back_to_it(self, client_in: Client, board: Board) -> None:
        response = client_in.post(
            f"{_playbook(board)}edit/", {"content": "# Rules", "base_version": 0}
        )

        assert (response.status_code, response["Location"]) == (302, _playbook(board))

    def test_the_index_lists_it_with_its_version(self, client_in: Client, board: Board) -> None:
        _write(board, "v1", "v2")

        page = _get(client_in, f"/b/{board.id}/settings/")

        listed = page[page.index('<ul aria-label="Sections"') :]
        assert f'href="{_playbook(board)}"' in listed
        assert "Version 2 · " in listed

    def test_a_board_without_one_says_so(self, client_in: Client, board: Board) -> None:
        assert "No playbook yet" in _get(client_in, f"/b/{board.id}/settings/")

    def test_a_board_of_another_workspace_is_404(self, client_in: Client) -> None:
        assert client_in.get(_playbook(BoardFactory.create())).status_code == 404


@pytest.mark.integration
@pytest.mark.django_db
class TestOldAddresses:
    @pytest.mark.parametrize("rest", ["", "edit/", "history/", "history/2/"])
    def test_the_board_s_playbook_moved_into_its_settings(
        self, client_in: Client, board: Board, rest: str
    ) -> None:
        response = client_in.get(f"/b/{board.id}/playbook/{rest}")

        assert (response.status_code, response["Location"]) == (
            301,
            f"{_playbook(board)}{rest}",
        )

    def test_the_workspace_address_opens_a_board_s(self, client_in: Client, board: Board) -> None:
        response = client_in.get(f"/playbook/history/?board={board.id}")

        assert (response.status_code, response["Location"]) == (
            302,
            f"{_playbook(board)}history/",
        )

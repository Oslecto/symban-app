"""The board's text search (K443): ?q= narrows the cards by title or key."""

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.boards._page_helpers import board_page
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import add_tag, create_tag, create_task
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


class Board:
    """To do: "Revisar ação do botão" (AL1), "Deploy" (AL2), "Login" (AL3, P0).
    Done: "Share" (AL4, P0)."""

    def __init__(self, person: User) -> None:
        workspace_id = person.membership.workspace_id
        actor = Actor.person(person.id)
        board = create_board.execute(
            workspace_id, BoardData(name="Alpha", template="blank", key_prefix="AL")
        )
        self.board_id = board.id
        todo, _doing, done = [c.id for c in list_columns.execute(workspace_id, board.id)]

        def card(column_id: int, title: str) -> int:
            return create_task.execute(
                workspace_id, column_id, TaskData(title=title), actor=actor
            ).id

        self.acao = card(todo, "Revisar ação do botão")
        self.deploy = card(todo, "Deploy")
        self.login = card(todo, "Login")
        self.share = card(done, "Share")
        self.p0 = create_tag.execute(workspace_id, board.id, "P0", "red", actor=actor)
        add_tag.execute(workspace_id, self.login, self.p0.id, actor=actor)
        add_tag.execute(workspace_id, self.share, self.p0.id, actor=actor)


def _open(client: Client, person: User, board: Board, **query: str) -> str:
    client.force_login(person)
    response = client.get(board_page(board.board_id), query)
    assert response.status_code == 200, response.status_code
    return response.content.decode()


def _shown(html: str, task_id: int) -> bool:
    return f'id="board-card-{task_id}"' in html and f'data-filtered-out="{task_id}"' not in html


def _search_box(html: str) -> str:
    return html.split('id="board-search"', 1)[1].split("</form>", 1)[0]


class TestBoardSearch:
    def test_finds_a_title_without_accents_and_counts_the_column(
        self, client: Client, person: User
    ) -> None:
        board = Board(person)

        html = _open(client, person, board, q="ACAO")

        assert _shown(html, board.acao)
        assert f'data-filtered-out="{board.deploy}"' in html
        assert f'data-filtered-out="{board.login}"' in html
        assert f'data-filtered-out="{board.share}"' in html
        assert 'aria-label="1 of 3 cards"' in html
        assert 'aria-label="0 of 1 cards"' in html
        assert html.count("No cards match here.") == 2

    @pytest.mark.parametrize("q", ["AL3", "al3", "3"])
    def test_finds_a_card_by_its_key_or_number(self, client: Client, person: User, q: str) -> None:
        board = Board(person)

        html = _open(client, person, board, q=q)

        assert _shown(html, board.login)
        assert not _shown(html, board.acao) and not _shown(html, board.deploy)

    def test_combines_with_the_label_filter(self, client: Client, person: User) -> None:
        board = Board(person)

        html = _open(client, person, board, labels=str(board.p0.id), q="sha")

        assert _shown(html, board.share)
        assert not _shown(html, board.login)
        # Clear filters drops the labels, not the text in the box.
        assert f'href="{board_page(board.board_id)}?q=sha" data-filter-clear' in html

    def test_the_live_poll_and_the_filter_links_keep_the_search(
        self, client: Client, person: User
    ) -> None:
        board = Board(person)

        html = _open(client, person, board, q="al3")

        assert f'data-live-url="/b/{board.board_id}/live/?q=al3"' in html
        assert f'?labels={board.p0.id}&amp;q=al3"' in html
        live = client.get(f"/b/{board.board_id}/live/", {"q": "al3", "v": "stale"}).content
        assert _shown(live.decode(), board.login)
        assert not _shown(live.decode(), board.deploy)

    def test_the_box_holds_the_search_and_the_rest_of_the_view(
        self, client: Client, person: User
    ) -> None:
        board = Board(person)

        box = _search_box(_open(client, person, board, labels=str(board.p0.id), q="Log in"))

        assert 'name="q" value="Log in"' in box
        assert f'<input type="hidden" name="labels" value="{board.p0.id}">' in box
        assert 'aria-label="Search cards by title or number"' in box

    def test_a_blank_search_shows_every_card(self, client: Client, person: User) -> None:
        board = Board(person)

        html = _open(client, person, board, q="   ")

        assert all(_shown(html, t) for t in (board.acao, board.deploy, board.login, board.share))
        assert f'data-live-url="/b/{board.board_id}/live/"' in html

    def test_a_query_past_the_box_cap_is_no_search(self, client: Client, person: User) -> None:
        board = Board(person)

        html = _open(client, person, board, q="x" * 201)

        assert all(_shown(html, t) for t in (board.acao, board.deploy, board.login, board.share))

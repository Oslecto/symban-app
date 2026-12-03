"""K438: a board's own "Keep it running" instruction is a page of the board's
settings, with the playbook's edit, history, version and restore pages and
a "Reset to default". The pages call the playbook use cases with
document=KEEP_RUNNING, the same as the MCP tools with keep_running."""

import pytest
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.boards.factories import BoardFactory
from apps.boards.models import Board
from apps.playbooks._playbook_helpers import stored
from apps.playbooks.domain.entities import Document
from apps.playbooks.usecases import update_playbook
from apps.workspaces.factories import MembershipFactory, a_person


@pytest.fixture
def board(db: None) -> Board:
    return BoardFactory.create(name="Sales")


@pytest.fixture
def client_in(client: Client, board: Board) -> Client:
    client.force_login(MembershipFactory.create(workspace=board.workspace).user)
    return client


def _url(board: Board, rest: str = "") -> str:
    return f"/b/{board.id}/settings/keep-running/{rest}"


def _get(client: Client, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200, response.status_code
    return response.content.decode()


def _write(board: Board, *texts: str) -> None:
    for text in texts:
        update_playbook.execute(
            board.workspace_id,
            text,
            actor=a_person(),
            board_id=board.id,
            document=Document.KEEP_RUNNING,
        )


def _keep_running_rows(board: Board) -> list[tuple[int, str]]:
    return [row[:2] for row in stored(board.workspace_id, document="keep_running")]


@pytest.mark.integration
@pytest.mark.django_db
class TestKeepRunningSettingsPage:
    def test_without_an_instruction_it_says_the_default_applies(
        self, client_in: Client, board: Board
    ) -> None:
        page = _get(client_in, _url(board))

        assert "<h1" in page and ">Keep it running</h1>" in page
        assert "No instruction for Sales yet: your AI gets the default message." in page
        assert f'href="{_url(board, "edit/")}"' in page
        assert "Reset to default" not in page

    def test_shows_the_current_instruction_and_a_reset(
        self, client_in: Client, board: Board
    ) -> None:
        _write(board, "Restart the session every day.")

        page = _get(client_in, _url(board))

        assert "Restart the session every day." in page
        assert "Version 1" in page
        assert f'action="{_url(board, "edit/")}"' in page
        assert ">Reset to default</button>" in page
        assert f'href="{_url(board, "history/")}"' in page

    def test_the_settings_nav_and_index_list_it(self, client_in: Client, board: Board) -> None:
        page = _get(client_in, _url(board))
        index = _get(client_in, f"/b/{board.id}/settings/")

        assert f'<a href="{_url(board)}" aria-current="page"' in page
        assert f'href="{_url(board)}"' in index
        assert "Default message" in index

    def test_saving_from_the_edit_page_writes_the_instruction_only(
        self, client_in: Client, board: Board
    ) -> None:
        response = client_in.post(
            _url(board, "edit/"),
            {"content": "Use Sonnet.", "base_version": 0, "action": "save"},
        )

        assert response.status_code == 302
        assert response["Location"] == _url(board)
        assert _keep_running_rows(board) == [(1, "Use Sonnet.")]
        assert stored(board.workspace_id) == []

    def test_reset_to_default_saves_an_empty_version(self, client_in: Client, board: Board) -> None:
        _write(board, "Use Sonnet.")

        response = client_in.post(
            _url(board, "edit/"), {"content": "", "base_version": 1, "action": "save"}
        )

        assert response.status_code == 302
        assert _keep_running_rows(board) == [(1, "Use Sonnet."), (2, "")]
        page = _get(client_in, _url(board))
        # Review on #503: the history exists, so say it was reset, not "none yet".
        assert "Using the default message: version 2 reset it." in page
        assert "No instruction for Sales yet" not in page
        assert f'href="{_url(board, "history/")}"' in page

    def test_history_version_and_restore(self, client_in: Client, board: Board) -> None:
        _write(board, "Use Sonnet.", "Use Opus.")

        history = _get(client_in, _url(board, "history/"))
        version = _get(client_in, _url(board, "history/1/"))
        response = client_in.post(_url(board, "history/1/restore/"), {"base_version": 2})

        assert f'href="{_url(board, "history/2/")}"' in history
        assert "Use Sonnet." in version
        assert response.status_code == 302
        assert _keep_running_rows(board) == [
            (1, "Use Sonnet."),
            (2, "Use Opus."),
            (3, "Use Sonnet."),
        ]

    def test_a_board_of_another_workspace_is_not_found(self, client_in: Client) -> None:
        theirs = BoardFactory.create()

        assert client_in.get(_url(theirs)).status_code == 404
        assert (
            client_in.post(
                _url(theirs, "edit/"), {"content": "x", "base_version": 0, "action": "save"}
            ).status_code
            == 404
        )


def _mine_url(board: Board, rest: str = "") -> str:
    return _url(board, f"mine/{rest}")


def _write_mine(board: Board, person_id: int, *texts: str) -> None:
    for text in texts:
        update_playbook.execute(
            board.workspace_id,
            text,
            actor=Actor.person(person_id),
            board_id=board.id,
            document=Document.KEEP_RUNNING,
            person_id=person_id,
        )


def _mine_rows(board: Board, person_id: int) -> list[tuple[int, str]]:
    rows = stored(board.workspace_id, document="keep_running", person_id=person_id)
    return [row[:2] for row in rows]


@pytest.mark.integration
@pytest.mark.django_db
class TestMyKeepRunningPage:
    """K438.2: each person's own instruction, under the board's, seen and
    edited only by them: the pages never take a person from the URL."""

    def test_the_board_page_links_to_mine(self, client_in: Client, board: Board) -> None:
        page = _get(client_in, _url(board))

        assert "Your instruction" in page
        assert f'href="{_mine_url(board)}"' in page
        assert "Only you see it." in page

    def test_without_mine_it_says_so(self, client_in: Client, board: Board) -> None:
        page = _get(client_in, _mine_url(board))

        assert ">Your Keep it running instruction</h1>" in page
        assert "You have no instruction of your own for Sales yet." in page
        assert f'href="{_mine_url(board, "edit/")}"' in page

    def test_saving_mine_writes_my_layer_only(self, client_in: Client, board: Board) -> None:
        me = client_in.session["_auth_user_id"]

        response = client_in.post(
            _mine_url(board, "edit/"),
            {"content": "I use Claude Desktop.", "base_version": 0, "action": "save"},
        )

        assert response.status_code == 302
        assert response["Location"] == _mine_url(board)
        assert _mine_rows(board, int(me)) == [(1, "I use Claude Desktop.")]
        assert _keep_running_rows(board) == []

    def test_history_restore_and_reset_of_mine(self, client_in: Client, board: Board) -> None:
        me = int(client_in.session["_auth_user_id"])
        _write_mine(board, me, "Mac", "Desktop")

        history = _get(client_in, _mine_url(board, "history/"))
        version = _get(client_in, _mine_url(board, "history/1/"))
        client_in.post(_mine_url(board, "history/1/restore/"), {"base_version": 2})
        page = _get(client_in, _mine_url(board))
        client_in.post(
            _mine_url(board, "edit/"), {"content": "", "base_version": 3, "action": "save"}
        )

        assert f'href="{_mine_url(board, "history/2/")}"' in history
        assert "Mac" in version
        assert ">Reset to default</button>" in page
        assert _mine_rows(board, me) == [(1, "Mac"), (2, "Desktop"), (3, "Mac"), (4, "")]

    def test_nobody_else_sees_or_changes_mine(
        self, client_in: Client, client: Client, board: Board
    ) -> None:
        other = MembershipFactory.create(workspace=board.workspace).user
        _write_mine(board, other.pk, "Bia's secret setup")

        mine = _get(client_in, _mine_url(board))
        version = client_in.get(_mine_url(board, "history/1/"))
        restore = client_in.post(_mine_url(board, "history/1/restore/"), {"base_version": 0})
        board_page = _get(client_in, _url(board))
        modal = _get(client_in, f"/b/{board.id}/keep-running/")

        assert "Bia&#x27;s secret setup" not in mine and "Bia's secret setup" not in mine
        assert version.status_code == 404
        assert restore.status_code == 404
        assert "secret setup" not in board_page
        assert "secret setup" not in modal
        assert _mine_rows(board, other.pk) == [(1, "Bia's secret setup")]

    def test_the_modal_names_my_layer(self, client_in: Client, board: Board) -> None:
        me = int(client_in.session["_auth_user_id"])
        _write(board, "Use Sonnet.")
        _write_mine(board, me, "I use Claude Desktop.")

        modal = _get(client_in, f"/b/{board.id}/keep-running/")

        assert (
            "Default message + this board's instruction (version 1) + yours (version 1)." in modal
        )
        assert "My own instruction (where it differs from the above, it wins):" in modal

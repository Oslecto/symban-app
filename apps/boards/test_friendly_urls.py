"""K345: a board's and a card's page answer at the friendly URL built by
apps/boards/domain/links.py, and every other spelling of the same ids
(the numeric URLs shared before, a slug gone stale) lands on it."""

import re
from typing import TYPE_CHECKING

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import resolve

from apps.boards import views as board_views
from apps.boards.domain.entities import BoardData
from apps.boards.domain.links import board_path, card_path
from apps.boards.usecases import create_board, list_columns, update_board
from apps.tasks import views as task_views
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse

HTMX = {"HX-Request": "true"}
CARD = "/b/{board}-sales-pipeline/t/{task}-s1-call-acao-ltda/"


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


def _board_with_task(user: User) -> tuple[int, int]:
    workspace_id = user.membership.workspace_id
    board = create_board.execute(workspace_id, BoardData(name="Sales Pipeline"))
    todo = list_columns.execute(workspace_id, board.id)[0]
    task = create_task.execute(
        workspace_id, todo.id, TaskData(title="Call Ação Ltda"), actor=a_person()
    )
    return board.id, task.id


def _assert_moved(response: "_MonkeyPatchedWSGIResponse", location: str, status: int = 301) -> None:
    assert (response.status_code, response["Location"]) == (status, location)
    assert response["Cache-Control"] == "no-store"


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardUrl:
    def test_the_friendly_url_shows_the_board(self, client: Client, person: User) -> None:
        board_id, _ = _board_with_task(person)
        client.force_login(person)

        response = client.get(f"/b/{board_id}-sales-pipeline/")

        assert response.status_code == 200
        assert response.context["board"].id == board_id

    def test_the_numeric_url_moves_to_the_friendly_one_keeping_the_query(
        self, client: Client, person: User
    ) -> None:
        board_id, _ = _board_with_task(person)
        client.force_login(person)

        response = client.get(f"/b/{board_id}/", {"subtasks": "hide"})

        _assert_moved(response, f"/b/{board_id}-sales-pipeline/?subtasks=hide")

    def test_a_stale_slug_moves_to_the_current_name(self, client: Client, person: User) -> None:
        board_id, _ = _board_with_task(person)
        update_board.execute(
            person.membership.workspace_id, board_id, name="Leads", actor=a_person()
        )
        client.force_login(person)

        response = client.get(f"/b/{board_id}-sales-pipeline/")

        _assert_moved(response, f"/b/{board_id}-leads/")

    def test_a_board_of_another_workspace_is_404_without_its_name(
        self, client: Client, person: User
    ) -> None:
        stranger = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
        board_id, _ = _board_with_task(stranger)
        client.force_login(person)

        response = client.get(f"/b/{board_id}/")

        assert response.status_code == 404
        assert b"sales-pipeline" not in response.content
        assert b"Sales Pipeline" not in response.content

    def test_anonymous_goes_to_login_with_the_path_asked_for(self, client: Client) -> None:
        response = client.get("/b/1/")

        assert response["Location"] == "/login/?next=/b/1/"

    def test_the_friendly_path_resolves_to_the_board_view(self) -> None:
        match = resolve(board_path(12, "Sales Pipeline"))

        assert (match.func, match.kwargs) == (board_views.board_view, {"board_id": 12})

    def test_the_sub_routes_stay_numeric(self) -> None:
        assert resolve("/b/12/live/").func == board_views.board_live_view
        assert resolve("/b/12/settings/").func == board_views.board_settings_view
        assert resolve("/b/12/settings/general/").func == board_views.board_general_view


@pytest.mark.integration
@pytest.mark.django_db
class TestCardUrl:
    def test_the_friendly_url_shows_the_board_with_the_card_open(
        self, client: Client, person: User
    ) -> None:
        board_id, task_id = _board_with_task(person)
        client.force_login(person)

        response = client.get(CARD.format(board=board_id, task=task_id))

        assert response.status_code == 200
        html = response.content.decode()
        assert "<title>S1 — Call Ação Ltda · Sales Pipeline · Symban</title>" in html
        [dialog] = re.findall(r'<dialog id="task-modal" [^>]*data-open[^>]*>', html)
        assert f'data-url="{CARD.format(board=board_id, task=task_id)}"' in dialog
        assert f'data-board-url="/b/{board_id}-sales-pipeline/"' in dialog

    @pytest.mark.parametrize(
        "old",
        [
            "/b/{board}/t/{task}/",
            "/b/{board}-old-name/t/{task}-k9-old-title/",
            "/b/{board}-sales-pipeline/t/{task}/",
        ],
    )
    def test_an_old_url_moves_to_the_friendly_one_keeping_the_query(
        self, client: Client, person: User, old: str
    ) -> None:
        board_id, task_id = _board_with_task(person)
        client.force_login(person)

        response = client.get(old.format(board=board_id, task=task_id), {"labels": "3"})

        _assert_moved(response, CARD.format(board=board_id, task=task_id) + "?labels=3")

    def test_a_card_of_another_board_moves_to_its_own_board(
        self, client: Client, person: User
    ) -> None:
        board_id, task_id = _board_with_task(person)
        other = create_board.execute(person.membership.workspace_id, BoardData(name="Dev"))
        client.force_login(person)

        response = client.get(f"/b/{other.id}-dev/t/{task_id}/")

        _assert_moved(response, CARD.format(board=board_id, task=task_id))

    def test_a_card_of_another_workspace_is_404_without_its_title(
        self, client: Client, person: User
    ) -> None:
        own_board, _ = _board_with_task(person)
        stranger = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
        _, their_task = _board_with_task(stranger)
        client.force_login(person)

        response = client.get(f"/b/{own_board}/t/{their_task}/")

        assert response.status_code == 404
        assert b"call-acao" not in response.content

    def test_the_friendly_path_resolves_to_the_card_view(self) -> None:
        match = resolve(card_path(12, "Sales", 34, "S1", "Call"))

        assert (match.func, match.kwargs) == (
            board_views.board_task_view,
            {"board_id": 12, "task_id": 34},
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestTaskUrl:
    def test_a_page_load_is_sent_once_to_the_friendly_url_not_permanently(
        self, client: Client, person: User
    ) -> None:
        board_id, task_id = _board_with_task(person)
        client.force_login(person)

        response = client.get(f"/t/{task_id}/", {"subtasks": "hide"})

        _assert_moved(response, CARD.format(board=board_id, task=task_id) + "?subtasks=hide", 302)
        assert "HX-Request" in response["Vary"]

    def test_htmx_still_gets_the_modal_and_varies_on_it(self, client: Client, person: User) -> None:
        _, task_id = _board_with_task(person)
        client.force_login(person)

        response = client.get(f"/t/{task_id}/", headers=HTMX)

        assert response.status_code == 200
        assert "tasks/_modal.html" in [t.name for t in response.templates]
        assert "HX-Request" in response["Vary"]

    def test_a_task_of_another_workspace_is_404(self, client: Client, person: User) -> None:
        stranger = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
        _, their_task = _board_with_task(stranger)
        client.force_login(person)

        response = client.get(f"/t/{their_task}/")

        assert response.status_code == 404
        assert b"call-acao" not in response.content

    def test_the_task_path_still_resolves_to_the_modal(self) -> None:
        assert resolve("/t/34/").func == task_views.task_view

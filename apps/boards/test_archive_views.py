"""K157.5: archive a board from Board settings, after the confirmation, and
undo it from the toast on the next board. Through the same use case as the
MCP `update_board` tool (archived)."""

import html
import re

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.agents.factories import AgentFactory
from apps.boards._page_helpers import board_page
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, get_board, list_columns, update_board
from apps.integrations.usecases import create_integration
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task, list_task_cards
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person

HTMX = {"HX-Request": "true"}
ARCHIVED = "This board is archived. Unarchive it first."


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


def _workspace_id(user: User) -> int:
    return user.membership.workspace_id


def _boards(user: User, *names: str) -> list[int]:
    return [create_board.execute(_workspace_id(user), BoardData(name=n)).id for n in names]


def _is_archived(user: User, board_id: int) -> bool:
    return get_board.execute(_workspace_id(user), board_id).archived_at is not None


def _archive(user: User, board_id: int) -> None:
    update_board.execute(_workspace_id(user), board_id, archived=True, actor=a_person())


def _dialog(page: str) -> str:
    match = re.search(r'<dialog id="confirm-archive-board".*?</dialog>', page, re.S)
    assert match, "no archive dialog"
    return match.group(0)


def _switcher(page: str) -> str:
    match = re.search(r'<ul [^>]*aria-label="Boards".*?</ul>', page, re.S)
    assert match, "no switcher"
    return match.group(0)


@pytest.mark.integration
@pytest.mark.django_db
class TestArchiveBlock:
    def test_settings_open_a_confirmation_that_counts_what_stops(
        self, client: Client, person: User
    ) -> None:
        sales, dev = _boards(person, "Sales", "Dev")
        AgentFactory.create(board_id=sales)
        AgentFactory.create(board_id=dev)
        todo = list_columns.execute(_workspace_id(person), sales)[0].id
        for name in ("Sentry", "Form"):
            create_integration.execute(
                _workspace_id(person), todo, name, "generic_json", actor=a_person()
            )
        client.force_login(person)

        page = client.get(f"/b/{sales}/settings/general/").content.decode()

        assert 'command="show-modal" commandfor="confirm-archive-board"' in page
        dialog = _dialog(page)
        assert 'role="alertdialog"' in dialog
        assert "Archive Sales?" in dialog
        assert "1 agent</strong>" in dialog
        assert "2 integrations</strong>" in dialog
        assert "Nothing is deleted" in dialog
        cancel, archive = dialog.index(">Cancel<"), dialog.index(">Archive board<")
        assert cancel < archive
        assert re.search(r'<button type="submit" autofocus[^>]*>Cancel</button>', dialog)
        assert f'action="/b/{sales}/archive/"' in dialog

    def test_the_last_active_board_offers_a_new_board_instead(
        self, client: Client, person: User
    ) -> None:
        [only] = _boards(person, "Only")
        client.force_login(person)

        dialog = _dialog(client.get(f"/b/{only}/settings/general/").content.decode())

        assert "A workspace keeps at least one active board." in dialog
        assert 'href="/boards/new/"' in dialog
        assert "/archive/" not in dialog

    def test_an_archived_board_offers_restore(self, client: Client, person: User) -> None:
        sales, _ = _boards(person, "Sales", "Dev")
        _archive(person, sales)
        client.force_login(person)

        page = client.get(f"/b/{sales}/settings/general/").content.decode()

        assert "This board is archived." in page
        assert f'action="/b/{sales}/unarchive/"' in page
        assert ">Restore board<" in page
        assert "confirm-archive-board" not in page


@pytest.mark.integration
@pytest.mark.django_db
class TestArchive:
    def test_a_get_or_a_cancel_changes_nothing(self, client: Client, person: User) -> None:
        sales, _ = _boards(person, "Sales", "Dev")
        client.force_login(person)

        assert client.get(f"/b/{sales}/archive/").status_code == 405
        client.get(f"/b/{sales}/settings/general/")

        assert not _is_archived(person, sales)

    def test_archives_and_goes_to_the_next_board_with_an_undo_toast(
        self, client: Client, person: User
    ) -> None:
        dev, ops, sales = _boards(person, "Dev", "Ops", "Sales")
        client.force_login(person)

        response = client.post(f"/b/{ops}/archive/")

        assert (response.status_code, response["Location"]) == (302, f"{board_page(sales)}")
        assert _is_archived(person, ops)
        page = client.get(response["Location"]).content.decode()
        assert "Archived Ops." in page
        assert f'action="/b/{ops}/unarchive/"' in page
        assert ">Undo<" in page
        assert f'href="{board_page(ops)}"' not in _switcher(page)
        assert "Archived Ops." not in client.get(board_page(dev)).content.decode()

    def test_the_last_active_board_is_refused(self, client: Client, person: User) -> None:
        [only] = _boards(person, "Only")
        client.force_login(person)

        response = client.post(f"/b/{only}/archive/")

        assert response["Location"] == f"/b/{only}/settings/general/"
        assert not _is_archived(person, only)
        page = client.get(response["Location"]).content.decode()
        assert "A workspace keeps at least one active board." in page

    def test_idempotent_a_second_post_archives_once(self, client: Client, person: User) -> None:
        sales, _ = _boards(person, "Sales", "Dev")
        client.force_login(person)
        client.post(f"/b/{sales}/archive/")
        stamped = get_board.execute(_workspace_id(person), sales).archived_at

        client.post(f"/b/{sales}/archive/")

        assert get_board.execute(_workspace_id(person), sales).archived_at == stamped

    def test_a_board_of_another_workspace_is_404(self, client: Client, person: User) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))
        create_board.execute(theirs.workspace_id, BoardData(name="Other"))
        client.force_login(person)

        assert client.post(f"/b/{theirs.id}/archive/").status_code == 404
        assert client.post(f"/b/{theirs.id}/unarchive/").status_code == 404
        assert get_board.execute(theirs.workspace_id, theirs.id).archived_at is None


@pytest.mark.integration
@pytest.mark.django_db
class TestUndo:
    def test_restores_the_board_with_its_tasks_and_back_in_the_switcher(
        self, client: Client, person: User
    ) -> None:
        sales, _ = _boards(person, "Sales", "Dev")
        todo = list_columns.execute(_workspace_id(person), sales)[0].id
        create_task.execute(_workspace_id(person), todo, TaskData("Call Acme"), actor=a_person())
        client.force_login(person)
        client.post(f"/b/{sales}/archive/")

        response = client.post(f"/b/{sales}/unarchive/")

        assert (response.status_code, response["Location"]) == (302, f"{board_page(sales)}")
        assert not _is_archived(person, sales)
        page = client.get(response["Location"]).content.decode()
        assert "Restored Sales." in page
        assert f'href="{board_page(sales)}"' in _switcher(page)
        cards = list_task_cards.execute(_workspace_id(person), sales)
        assert [card.title for card in cards] == ["Call Acme"]


@pytest.mark.integration
@pytest.mark.django_db
class TestWritesOnAnArchivedBoard:
    """From K157.4: a write on an archived board was a 500. It now goes to
    the board's settings, which say it is archived and offer Restore."""

    def test_a_form_post_goes_to_the_boards_settings(self, client: Client, person: User) -> None:
        sales, _ = _boards(person, "Sales", "Dev")
        todo = list_columns.execute(_workspace_id(person), sales)[0].id
        _archive(person, sales)
        client.force_login(person)

        response = client.post(f"/c/{todo}/tasks/", {"title": "Call Acme"})

        assert (response.status_code, response["Location"]) == (
            303,
            f"/b/{sales}/settings/general/",
        )
        assert list_task_cards.execute(_workspace_id(person), sales) == []

    def test_an_htmx_post_is_a_409_that_says_so_and_redirects(
        self, client: Client, person: User
    ) -> None:
        sales, _ = _boards(person, "Sales", "Dev")
        todo = list_columns.execute(_workspace_id(person), sales)[0].id
        _archive(person, sales)
        client.force_login(person)

        response = client.post(f"/c/{todo}/tasks/", {"title": "Call Acme"}, headers=HTMX)

        assert response.status_code == 409
        assert response.content.decode() == ARCHIVED
        assert response["HX-Redirect"] == f"/b/{sales}/settings/general/"


@pytest.mark.integration
@pytest.mark.django_db
class TestNameOfAnArchivedBoard:
    def test_a_rename_to_it_says_an_archived_board_has_it(
        self, client: Client, person: User
    ) -> None:
        sales, dev = _boards(person, "Sales", "Dev")
        _archive(person, sales)
        client.force_login(person)

        response = client.post(f"/b/{dev}/settings/general/", {"name": "sales"})

        assert response.status_code == 422
        assert html.escape("An archived board already has this name.") in response.content.decode()

    def test_a_new_board_with_it_says_so(self, client: Client, person: User) -> None:
        sales, _ = _boards(person, "Sales", "Dev")
        _archive(person, sales)
        client.force_login(person)

        response = client.post("/boards/new/", {"name": "Sales", "template": "blank"})

        assert "An archived board already has this name." in response.content.decode()

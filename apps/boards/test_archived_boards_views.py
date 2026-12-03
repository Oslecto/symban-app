"""K157.6: where archived boards are found again: since K403.2, the
"Boards" area's Archived tab, each with Restore; an archived board's old
link (board or task) opens its summary with "Restore board". Restore is the
same use case as the MCP `update_board` tool (archived: false)."""

import re

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._page_helpers import board_page, card_page
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, get_board, list_columns, update_board
from apps.integrations.usecases import create_integration
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task, list_task_cards
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory, a_person

ARCHIVED_ON = r"[A-Z][a-z]{2} \d{1,2}, \d{4}"


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


def _workspace_id(user: User) -> int:
    return user.membership.workspace_id


def _boards(user: User, *names: str) -> list[int]:
    return [create_board.execute(_workspace_id(user), BoardData(name=n)).id for n in names]


def _archive(user: User, board_id: int, actor: Actor | None = None) -> None:
    update_board.execute(_workspace_id(user), board_id, archived=True, actor=actor or a_person())


def _add_tasks(user: User, board_id: int, *titles: str) -> None:
    todo = list_columns.execute(_workspace_id(user), board_id)[0].id
    for title in titles:
        create_task.execute(_workspace_id(user), todo, TaskData(title), actor=a_person())


def _ana() -> Actor:
    return Actor.person(UserFactory.create(first_name="Ana", last_name="Lima").pk)


def _text(page: str) -> str:
    """The page's words, tags dropped and whitespace collapsed."""
    return " ".join(re.sub(r"<[^>]+>", " ", page).split())


@pytest.mark.integration
@pytest.mark.django_db
class TestArchivedBoardsPage:
    def test_old_links_land_on_the_boards_area_archived_tab(
        self, client: Client, person: User
    ) -> None:
        # K403.2 (request 469, default 3): the list is the area's Archived tab.
        _boards(person, "Sales")
        client.force_login(person)

        response = client.get("/boards/archived/")

        assert (response.status_code, response["Location"]) == (
            302,
            "/settings/boards/?tab=archived",
        )

    def test_restore_from_the_area_goes_back_to_its_archived_tab(
        self, client: Client, person: User
    ) -> None:
        _, old = _boards(person, "Sales", "Old")
        _archive(person, old)
        client.force_login(person)

        response = client.post(f"/b/{old}/unarchive/", {"from": "manage"}, follow=True)

        assert response.redirect_chain == [("/settings/boards/?tab=archived", 302)]
        assert "Restored Old. It is back in Active." in _text(response.content.decode())
        assert get_board.execute(_workspace_id(person), old).archived_at is None

    def test_restore_goes_to_the_board_with_a_toast_and_a_highlight(
        self, client: Client, person: User
    ) -> None:
        _, old = _boards(person, "Sales", "Old")
        _archive(person, old)
        client.force_login(person)

        response = client.post(f"/b/{old}/unarchive/")

        assert (response.status_code, response["Location"]) == (302, f"{board_page(old)}")
        page = client.get(response["Location"]).content.decode()
        assert "Restored Old." in page
        assert "board-restored" in page
        assert get_board.execute(_workspace_id(person), old).archived_at is None
        assert "board-restored" not in client.get(board_page(old)).content.decode()


@pytest.mark.integration
@pytest.mark.django_db
class TestArchivedBoardSummary:
    def test_the_board_link_shows_the_summary_not_the_board(
        self, client: Client, person: User
    ) -> None:
        _, old = _boards(person, "Sales", "Old")
        _add_tasks(person, old, "Call Acme", "Send deck", "Book demo")
        AgentFactory.create(board_id=old)
        todo = list_columns.execute(_workspace_id(person), old)[0].id
        for name in ("Sentry", "Form"):
            create_integration.execute(
                _workspace_id(person), todo, name, "generic_json", actor=a_person()
            )
        _archive(person, old, _ana())
        client.force_login(person)

        response = client.get(board_page(old))

        page = response.content.decode()
        text = _text(page)
        assert response.status_code == 200
        assert 'id="board"' not in page
        assert re.search(rf"Old Archived Archived {ARCHIVED_ON} by Ana Lima", text)
        for count in ("3 tasks", "3 columns", "1 agent", "2 integrations"):
            assert count in text
        assert f'action="/b/{old}/unarchive/"' in page
        assert "Restore board" in text

    def test_a_task_link_shows_the_summary(self, client: Client, person: User) -> None:
        _, old = _boards(person, "Sales", "Old")
        _add_tasks(person, old, "Call Acme")
        (card,) = list_task_cards.execute(_workspace_id(person), old)
        _archive(person, old)
        client.force_login(person)

        page = client.get(card_page(card.id)).content.decode()

        assert 'id="board"' not in page
        assert "Call Acme" not in page
        assert "Restore board" in _text(page)

    def test_restore_brings_the_board_back_intact(self, client: Client, person: User) -> None:
        _, old = _boards(person, "Sales", "Old")
        _add_tasks(person, old, "Call Acme", "Send deck")
        _archive(person, old)
        client.force_login(person)

        client.post(f"/b/{old}/unarchive/")

        page = client.get(board_page(old)).content.decode()
        assert 'id="board"' in page
        assert "Call Acme" in page and "Send deck" in page

    def test_a_board_of_another_workspace_is_404(self, client: Client, person: User) -> None:
        theirs = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
        _, hidden = _boards(theirs, "Theirs", "Their old")
        _archive(theirs, hidden)
        _boards(person, "Sales")
        client.force_login(person)

        assert client.get(board_page(hidden)).status_code == 404

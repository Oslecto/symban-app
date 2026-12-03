"""K320: the board's "finish setting up" banner, its two calls, the link
back into the onboarding assistant and the green note the live poll turns
it into."""

import re

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._page_helpers import board_page, card_page
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.oauth.factories import oauth_connection
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


def workspace_id_of(user: User) -> int:
    return user.membership.workspace_id


def a_board(person: User) -> tuple[int, int]:
    """(board id, its first column id)."""
    workspace_id = workspace_id_of(person)
    board = create_board.execute(workspace_id, BoardData(name="Sales"))
    return board.pk, list_columns.execute(workspace_id, board.pk)[0].id


def banner(html: str) -> str | None:
    """The #setup-banner element's HTML, or None without one."""
    match = re.search(r'<div id="setup-banner".*?</section>\s*</div>', html, re.S)
    return match.group(0) if match else None


def text_of(fragment: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", fragment)).strip()


def resume_link(fragment: str) -> str:
    match = re.search(r'<a href="([^"]+)" aria-label="([^"]+)"', fragment)
    assert match is not None
    return f"{match.group(2)} -> {match.group(1).replace('&amp;', '&')}"


def agent_writes_a_card(person: User, column_id: int) -> None:
    workspace_id = workspace_id_of(person)
    agent = AgentFactory.create(workspace_id=workspace_id)
    create_task.execute(
        workspace_id, column_id, TaskData(title="First"), actor=Actor.agent(agent.id)
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestSetupBannerOnTheBoard:
    def test_a_new_workspace_is_asked_to_connect_its_ai(self, client: Client, person: User) -> None:
        board_id, _ = a_board(person)
        client.force_login(person)

        html = banner(client.get(board_page(board_id)).content.decode())

        assert html is not None
        assert 'aria-label="Finish setup"' in html
        assert f'data-workspace="{workspace_id_of(person)}"' in html
        assert text_of(html) == "! Finish setting up. Connect your AI \u00d7"
        # No app picked yet in this session: the assistant's first step.
        assert resume_link(html) == "Connect your AI -> /boards/welcome/?from=banner"

    def test_resumes_on_connecting_the_app_already_picked(
        self, client: Client, person: User
    ) -> None:
        board_id, _ = a_board(person)
        client.force_login(person)
        client.get("/boards/welcome/connect/?app=claude")

        html = banner(client.get(board_page(board_id)).content.decode())

        assert html is not None
        assert resume_link(html) == (
            "Connect your AI -> /boards/welcome/connect/?app=claude&from=banner"
        )

    def test_a_connected_workspace_is_asked_to_send_the_message(
        self, client: Client, person: User
    ) -> None:
        board_id, _ = a_board(person)
        oauth_connection(workspace_id_of(person), person.pk)
        client.force_login(person)
        client.get("/boards/welcome/connect/?app=grok")

        html = banner(client.get(board_page(board_id)).content.decode())

        assert html is not None
        assert text_of(html) == "! Almost there. Send your AI one message. Continue setup \u00d7"
        assert resume_link(html) == "Continue setup -> /boards/welcome/talk/?app=grok&from=banner"

    def test_shows_on_the_board_of_make_a_board_myself(self, client: Client, person: User) -> None:
        client.force_login(person)
        created = client.post("/boards/welcome/board/", {"name": "Sales", "area": "sales"})

        html = banner(client.get(created["Location"]).content.decode())

        assert html is not None
        assert "Finish setting up." in text_of(html)

    def test_shows_with_a_card_open_too(self, client: Client, person: User) -> None:
        _, column_id = a_board(person)
        task = create_task.execute(
            workspace_id_of(person),
            column_id,
            TaskData(title="Mine"),
            actor=Actor.person(person.id),
        )
        client.force_login(person)

        assert banner(client.get(card_page(task.id)).content.decode()) is not None

    def test_a_workspace_where_an_agent_wrote_never_sees_it(
        self, client: Client, person: User
    ) -> None:
        board_id, column_id = a_board(person)
        agent_writes_a_card(person, column_id)
        client.force_login(person)

        assert 'id="setup-banner"' not in client.get(board_page(board_id)).content.decode()

    def test_loads_its_script(self, client: Client, person: User) -> None:
        board_id, _ = a_board(person)
        client.force_login(person)

        assert "/static/boards/setup_banner.js" in client.get(board_page(board_id)).content.decode()


@pytest.mark.integration
@pytest.mark.django_db
class TestSetupBannerLive:
    def test_the_first_agent_write_turns_it_into_the_done_note(
        self, client: Client, person: User
    ) -> None:
        board_id, column_id = a_board(person)
        client.force_login(person)
        before = client.get(f"/b/{board_id}/live/")
        agent_writes_a_card(person, column_id)

        response = client.get(
            f"/b/{board_id}/live/",
            {"v": before["X-Board-Version"], "since": before["X-Board-Cursor"]},
        )

        html = banner(response.content.decode())
        assert html is not None
        assert 'hx-swap-oob="true"' in html
        assert 'data-stage="done"' in html
        assert text_of(html) == "✓ Your AI wrote its first card. Open S1 \u00d7"
        news = re.search(r"<p hidden data-live-announcement>(.*?)</p>", response.content.decode())
        assert news is not None
        assert news.group(1).endswith(" Your AI wrote its first card: S1.")
        task_id = re.search(r'href="/b/\d+/t/(\d+)/"', html)
        assert task_id is not None
        assert f'hx-get="/t/{task_id.group(1)}/"' in html

    def test_a_poll_after_the_note_leaves_it_in_place(self, client: Client, person: User) -> None:
        board_id, column_id = a_board(person)
        client.force_login(person)
        agent_writes_a_card(person, column_id)
        seen = client.get(f"/b/{board_id}/live/")
        create_task.execute(
            workspace_id_of(person),
            column_id,
            TaskData(title="More"),
            actor=Actor.person(person.id),
        )

        response = client.get(
            f"/b/{board_id}/live/",
            {"v": seen["X-Board-Version"], "since": seen["X-Board-Cursor"]},
        )

        # No out-of-band banner: the page keeps the note it shows.
        assert response.status_code == 200
        assert 'id="setup-banner"' not in response.content.decode()

    def test_a_persons_change_keeps_the_call(self, client: Client, person: User) -> None:
        board_id, column_id = a_board(person)
        client.force_login(person)
        before = client.get(f"/b/{board_id}/live/")
        create_task.execute(
            workspace_id_of(person),
            column_id,
            TaskData(title="Mine"),
            actor=Actor.person(person.id),
        )

        response = client.get(
            f"/b/{board_id}/live/",
            {"v": before["X-Board-Version"], "since": before["X-Board-Cursor"]},
        )

        html = banner(response.content.decode())
        assert html is not None
        assert 'data-stage="connect"' in html

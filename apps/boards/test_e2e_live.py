"""The open board follows changes made by others even when the socket's
signal is lost (K353). The board's WebSocket is faked in the browser: it
opens and answers the heartbeat, but never says "board.changed", as when
the server's send times out or Redis drops it (boards/gateways/
live_gateway.py logs that and moves on). The board must still show the
change within a minute, through tasks/live.js's safety check, on its own
and with a card open (by deep link or by a click) and then closed (by its
Close link, with a save still on its way (K103), or by the browser's Back). The page's clock is Playwright's, so the minute passes at once."""

import re
from collections.abc import Callable, Iterator

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, Route, WebSocketRoute, expect

from apps.agents.domain.actors import Actor
from apps.boards.domain.links import board_path, card_path
from apps.tasks._e2e_helpers import SignedInBoard, a_signed_in_board, card_in
from apps.tasks.usecases import move_task

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

SOCKET = re.compile(r"/ws/b/\d+/$")
# SAFETY_MS in tasks/live.js, plus a step.
A_MINUTE_MS = 65_000
# Under the socket's 10 s wait for a pong (PONG_WAIT_MS in tasks/live.js).
STEP_MS = 5_000


@pytest.fixture
def silent_socket(page: Page) -> Iterator[list[WebSocketRoute]]:
    """The board's socket, connected but deaf: it answers "ping" so it stays
    up, and never passes on a change. Yields the sockets the page opened."""
    opened: list[WebSocketRoute] = []

    def handle(ws: WebSocketRoute) -> None:
        opened.append(ws)
        ws.on_message(lambda message: ws.send("pong") if message == "ping" else None)

    page.route_web_socket(SOCKET, handle)
    page.clock.install()
    yield opened


def open_with_socket_up(page: Page, url: str, opened: list[WebSocketRoute]) -> None:
    """Load the page and wait for the check its socket's open makes, so a
    change made after this is one only the socket (or a poll) can bring."""
    with page.expect_response(lambda response: "/live/" in response.url):
        page.goto(url)
    assert len(opened) == 1


def a_minute_passes(page: Page, opened: list[WebSocketRoute]) -> None:
    """Move the page's clock a minute on, in steps: each step lets the
    heartbeat's ping and its pong go through, so the socket stays up. Still
    one socket at the end, so a change shown came from no reconnect."""
    for _ in range(A_MINUTE_MS // STEP_MS):
        page.clock.fast_forward(STEP_MS)
        page.evaluate("0")
    assert len(opened) == 1


def moved_by_the_agent(board: SignedInBoard, task_id: int, column: str) -> None:
    """The agent moves the card, here on the test's thread. Its signal is
    lost twice over: the faked socket never passes one on, and the send
    itself fails on this thread (Playwright's event loop refuses
    async_to_sync, logged by Django's robust on_commit)."""
    move_task.execute(
        board.workspace_id, task_id, board.column_id(column), actor=Actor.agent(board.agent_id)
    )


def test_the_board_shows_a_change_whose_signal_was_lost(
    page: Page, sign_in: Callable[[User], None], silent_socket: list[WebSocketRoute]
) -> None:
    """The old numeric URL redirects to this one before live.js starts
    (apps/boards/test_friendly_urls.py), so one address is enough (K367)."""
    board = a_signed_in_board(sign_in)
    task_id = board.task("Triage the bug report")
    open_with_socket_up(page, board_path(board.board_id, "Launch"), silent_socket)

    moved_by_the_agent(board, task_id, "Doing")
    a_minute_passes(page, silent_socket)

    expect(card_in(page, "Doing", "Triage the bug report")).to_have_count(1)
    expect(card_in(page, "To do", "Triage the bug report")).to_have_count(0)


def test_a_card_opened_by_its_link_and_the_board_follow_and_go_on_after_closing(
    page: Page, sign_in: Callable[[User], None], silent_socket: list[WebSocketRoute]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Triage the bug report")
    other_id = board.task("Write the release notes")
    open_with_socket_up(
        page,
        card_path(board.board_id, "Launch", task_id, "L1", "Triage the bug report"),
        silent_socket,
    )
    dialog = page.get_by_role("dialog")
    expect(dialog.locator("#task-column-name")).to_have_text("To do")

    moved_by_the_agent(board, task_id, "Doing")
    a_minute_passes(page, silent_socket)

    expect(card_in(page, "Doing", "Triage the bug report")).to_have_count(1)
    expect(dialog.locator("#task-column-name")).to_have_text("Doing")

    # K103: closed while the title's save is still on its way. Its answer
    # lands on no modal; the board must still show it and go on following.
    held: list[Route] = []
    page.route("**/edit/", lambda route: held.append(route))
    dialog.locator("#task-modal-title").get_by_role("button").click()
    dialog.get_by_label("Task title").fill("Triage the crash report")
    dialog.get_by_label("Task title").press("Enter")
    dialog.get_by_role("link", name="Close").click()
    expect(dialog).to_have_count(0)
    assert len(held) == 1
    held[0].continue_()
    expect(card_in(page, "Doing", "Triage the crash report")).to_have_count(1)

    moved_by_the_agent(board, other_id, "Done")
    a_minute_passes(page, silent_socket)

    expect(card_in(page, "Done", "Write the release notes")).to_have_count(1)


def test_a_card_opened_by_a_click_and_the_board_follow_and_go_on_after_back(
    page: Page, sign_in: Callable[[User], None], silent_socket: list[WebSocketRoute]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Triage the bug report")
    other_id = board.task("Write the release notes")
    open_with_socket_up(page, board_path(board.board_id, "Launch"), silent_socket)
    page.get_by_role("link", name="Triage the bug report").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.locator("#task-column-name")).to_have_text("To do")

    moved_by_the_agent(board, task_id, "Doing")
    a_minute_passes(page, silent_socket)

    expect(card_in(page, "Doing", "Triage the bug report")).to_have_count(1)
    expect(dialog.locator("#task-column-name")).to_have_text("Doing")

    page.go_back()
    expect(dialog).to_have_count(0)
    moved_by_the_agent(board, other_id, "Done")
    a_minute_passes(page, silent_socket)

    expect(card_in(page, "Done", "Write the release notes")).to_have_count(1)

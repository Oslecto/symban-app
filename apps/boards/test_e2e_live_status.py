"""The header says when live updates are paused (K354): the board's socket
has been down for 15 s while the poll still answers. It shows "Live updates
paused" (only a hollow ring below 640px) and goes away once the socket
speaks again, saying "Live updates resumed" once to screen readers. When it
is due (never for a short drop or the server's 5-minute recycle, close
4000) and that a failing poll takes its place are the rules of
tasks/live_status.js, proved by apps/tasks/static/tasks/live_status.test.js
(K367).

The board's WebSocket is faked in the browser and the page's clock is
Playwright's, so the seconds pass at once. Math.random is pinned to 0.5, so
tasks/live.js reconnects with no jitter: after 1, 3, 8, 18 and 48 s."""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Locator, Page, WebSocketRoute, expect

from apps.boards.domain.links import board_path
from apps.tasks._e2e_helpers import a_signed_in_board

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

SOCKET = re.compile(r"/ws/b/\d+/$")
PAUSED = "Live updates paused"
DROPPED = 1011
# Below 640px the words stay for screen readers only (Tailwind's `sm`).
NARROW = 640


@dataclass
class FakeServer:
    """The server end of the board's socket. `up` False refuses every new
    connection, as a server that is down; `opened` holds the ones it took."""

    up: bool = True
    opened: list[WebSocketRoute] = field(default_factory=list)

    def handle(self, ws: WebSocketRoute) -> None:
        if not self.up:
            ws.close(code=DROPPED)
            return
        self.opened.append(ws)
        ws.on_message(lambda message: ws.send("pong") if message == "ping" else None)


@pytest.fixture
def server(page: Page) -> Iterator[FakeServer]:
    fake = FakeServer()
    page.add_init_script("Math.random = () => 0.5;")
    page.route_web_socket(SOCKET, fake.handle)
    page.clock.install()
    yield fake


def open_board(page: Page, sign_in: Callable[[User], None], server: FakeServer) -> None:
    """The board, with its socket open and the check that open makes done."""
    board = a_signed_in_board(sign_in)
    with page.expect_response(lambda response: "/live/" in response.url):
        page.goto(board_path(board.board_id, "Launch"))
    assert len(server.opened) == 1
    # From here only seconds_pass moves time: no heartbeat, poll or warning
    # fires while the test waits on the page.
    page.clock.pause_at(datetime.fromtimestamp(page.evaluate("Date.now()") / 1000 + 1))


def seconds_pass(page: Page, seconds: int, check: Callable[[], None] = lambda: None) -> None:
    """Move the page's clock on one second at a time, running `check` after
    each, so a state that only flashed by would still be caught."""
    for _ in range(seconds):
        page.clock.fast_forward(1_000)
        page.evaluate("0")
        check()


def drop(server: FakeServer) -> None:
    server.up = False
    server.opened[-1].close(code=DROPPED)


def status(page: Page) -> Locator:
    return page.locator("#live-status")


def nothing_shows(page: Page) -> Callable[[], None]:
    """Read at once, not with expect(): its retry would wait for a warning
    that flashed by to go away again."""

    def check() -> None:
        assert page.evaluate("document.getElementById('live-status').textContent") == ""

    return check


@pytest.mark.both_widths
def test_a_long_drop_shows_paused_and_its_end_is_said_once(
    page: Page, sign_in: Callable[[User], None], server: FakeServer
) -> None:
    open_board(page, sign_in, server)
    drop(server)

    seconds_pass(page, 14, nothing_shows(page))
    seconds_pass(page, 1)

    expect(status(page)).to_have_text(
        "Live updates paused. The board still refreshes every few seconds."
    )
    expect(status(page)).to_have_attribute("title", re.compile("still refreshes"))
    expect(status(page).get_by_text("Retry")).to_have_count(0)
    expect(status(page).locator(".live-ring")).to_be_visible()  # aria-hidden, no name
    # Playwright counts .sr-only's 1px box as visible: measure the words.
    width = (
        status(page)
        .get_by_text(PAUSED, exact=True)
        .evaluate("words => words.getBoundingClientRect().width")
    )
    narrow = page.viewport_size is not None and page.viewport_size["width"] < NARROW
    assert width <= 1 if narrow else width > 50

    server.up = True
    seconds_pass(page, 3)  # the reconnect due at 18 s opens
    assert len(server.opened) == 2
    expect(status(page)).to_contain_text(PAUSED)  # open is not proof yet
    server.opened[-1].send("pong")
    resumed = page.locator("#live-resumed")
    expect(resumed).to_have_text("Live updates resumed")
    seconds_pass(page, 1)  # past the 120 ms fade

    expect(status(page)).to_be_empty()
    expect(status(page)).not_to_have_attribute("title", re.compile("."))
    seconds_pass(page, 3)
    expect(resumed).to_be_empty()
    server.opened[-1].send("pong")
    seconds_pass(page, 1)
    expect(resumed).to_be_empty()

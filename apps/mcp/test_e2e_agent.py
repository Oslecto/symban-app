"""An agent and a person on one board, in a real browser (K278.2): the agent
creates and moves a card over MCP (JSON-RPC over HTTP to the live server's
/mcp, with a workspace token), and the board the person has open shows each
change without a reload, through its live updates (tasks/live.js)."""

import itertools
import json
import urllib.request
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect

from apps.agents.domain.actors import Actor
from apps.agents.usecases import issue_workspace_token
from apps.conftest import E2E_TIMEOUT_MS
from apps.tasks._e2e_helpers import a_signed_in_board, card_in

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

CARD = "Triage the bug report"
# The live server serves no WebSocket, so the board asks for news every 8 s
# (POLL_MS in tasks/live.js): a change can wait that long before the board
# even asks, on top of the usual ceiling for the answer.
LIVE_TIMEOUT_MS = 8_000 + E2E_TIMEOUT_MS


class McpClient:
    """An agent runtime: tools/call over HTTP with its connection's token.
    Any: pytest-django's LiveServer."""

    def __init__(self, live_server: Any, token: str) -> None:
        self.url = f"{live_server.url}/mcp"
        self.token = token
        self.ids = itertools.count(1)

    def call(self, tool: str, **arguments: object) -> dict[str, Any]:
        """The tool's structured result. Any: JSON from the server."""
        body = {
            "jsonrpc": "2.0",
            "id": next(self.ids),
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }
        request = urllib.request.Request(
            self.url,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"},
        )
        with urllib.request.urlopen(request, timeout=E2E_TIMEOUT_MS / 1000) as response:
            answer = json.load(response)
        assert "error" not in answer, answer
        result = answer["result"]
        assert result["isError"] is False, result["content"]
        content: dict[str, Any] = result["structuredContent"]
        return content


@pytest.fixture
def lenient_expect() -> Iterator[None]:
    """expect() waits up to LIVE_TIMEOUT_MS in this test, then back."""
    expect.set_options(timeout=LIVE_TIMEOUT_MS)
    yield
    expect.set_options(timeout=E2E_TIMEOUT_MS)


def test_an_agent_creates_and_moves_a_card_and_the_open_board_follows(
    page: Page, sign_in: Callable[[User], None], live_server: Any, lenient_expect: None
) -> None:
    board = a_signed_in_board(sign_in)
    token = issue_workspace_token.execute(board.workspace_id, "e2e", Actor.person(board.user.id))
    agent = McpClient(live_server, token.raw)
    page.goto(f"/b/{board.board_id}/")
    expect(card_in(page, "To do", CARD)).to_have_count(0)

    created = agent.call(
        "create_task",
        title=CARD,
        board_id=board.board_id,
        column_name="To do",
        event_id="e2e-create",
        as_agent=board.agent_id,
    )
    expect(card_in(page, "To do", CARD)).to_be_visible()

    agent.call(
        "move_tasks",
        task_ids=[created["task"]["id"]],
        column_name="Doing",
        event_id="e2e-move",
        as_agent=board.agent_id,
    )
    expect(card_in(page, "Doing", CARD)).to_be_visible()
    expect(card_in(page, "To do", CARD)).to_have_count(0)

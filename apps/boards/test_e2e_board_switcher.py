"""Switching boards from the top bar between 640px and 1023px (K423): with
every chip in the bar (a private board, agents that ran, requests waiting
on other boards), the switcher kept nothing of its width and the avatar
was pushed off screen, so the board could not be changed. Below 1024px the
chips keep only their icon or number; what each one renders is the
server's HTML, proved by apps/boards/test_views.py."""

from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board
from apps.tasks._e2e_helpers import SignedInBoard, a_signed_in_board
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.usecases import assign_task, request_approval, set_agent_status

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

OTHER = "Roadmap"


def _a_crowded_top_bar(sign_in: Callable[[User], None]) -> SignedInBoard:
    """The board's agent just reported on a card, and another board has a
    request waiting on the person: the agents chip and the waiting pill
    both show next to the access badge and the filter."""
    board = a_signed_in_board(sign_in)
    task_id = board.task("Call Acme")
    agent = Actor.agent(board.agent_id)
    assign_task.execute(board.workspace_id, task_id, agent, actor=Actor.person(board.user.id))
    set_agent_status.execute(agent, task_id, AgentStatus.WORKING)

    other_id = create_board.execute(board.workspace_id, BoardData(name=OTHER)).id
    other = SignedInBoard(
        board.user, board.workspace_id, other_id, AgentFactory.create(board_id=other_id).id
    )
    request_approval.execute(
        Actor.agent(other.agent_id),
        board.workspace_id,
        other.task("Ship it"),
        "Ok?",
        None,
        "k423-wait",
    )
    return board


@pytest.mark.parametrize("browser_context_args", [640], indirect=True, ids=["640px"])
def test_the_switcher_keeps_the_board_name_and_switches_boards(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = _a_crowded_top_bar(sign_in)
    page.goto(f"/b/{board.board_id}/")
    name = page.get_by_role("heading", name="Launch", level=1)
    header = page.locator("header").first

    for width in (1023, 768, 640):
        page.set_viewport_size({"width": width, "height": 800})
        expect(page.locator("#waiting-pill")).to_be_visible()
        assert name.bounding_box()["width"] >= 40, width  # type: ignore[index] # visible, so a box
        assert header.evaluate("el => el.scrollWidth <= el.clientWidth"), width
        expect(page.get_by_label("Account menu", exact=False)).to_be_in_viewport()

    page.get_by_label("Current board: Launch. Switch board").click()
    page.get_by_role("link", name=OTHER).click()
    expect(page.get_by_role("heading", name=OTHER, level=1)).to_be_visible()

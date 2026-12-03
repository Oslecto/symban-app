"""Answering an agent's approval request in a real browser (K278.2): the
card's quick approve and the modal's options (K269). A free reply's form is
the server's (apps/tasks/test_views.py) and is clicked in a browser by
test_e2e_answer_draft.py. Each test then reads the request as the agent would
(get_approval_request), once the page shows the server's answer."""

from collections.abc import Callable, Sequence

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect

from apps.agents.domain.actors import Actor
from apps.tasks._e2e_helpers import SignedInBoard, a_signed_in_board, card_in
from apps.tasks.usecases import get_approval_request, request_approval

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

CARD = "Send the newsletter"
OPTIONS = ("Send today", "Send on Monday", "Do not send")


def _asks(
    board: SignedInBoard, options: Sequence[str] | None = None, multiple: bool = False
) -> tuple[int, int]:
    """The board's agent asks on a new card: (task id, request id)."""
    task_id = board.task(CARD)
    request = request_approval.execute(
        Actor.agent(board.agent_id),
        board.workspace_id,
        task_id,
        "Send the newsletter to 3,000 people?",
        "Send",
        f"e2e-ask-{task_id}",
        options=options,
        multiple=multiple,
    )
    return task_id, request.id


def _answered(board: SignedInBoard, request_id: int) -> tuple[str, tuple[str, ...], str]:
    """(state, choices, answer) of the request, as get_approval_request
    gives them to the agent."""
    request = get_approval_request.execute(board.workspace_id, request_id)
    return request.state, request.choices, request.answer


def _open_card(page: Page, task_id: int) -> None:
    page.goto(f"/t/{task_id}/")
    expect(page.locator("#task-modal-title")).to_be_visible()


def _expect_answered_in_the_modal(page: Page, status: str) -> None:
    """The server's answer: the live region says it and the wait box goes."""
    expect(page.locator("#task-modal-status")).to_have_text(status)
    expect(page.locator("#task-wait-slot [data-waitbox]")).to_have_count(0)


def test_approves_from_the_card(page: Page, sign_in: Callable[[User], None]) -> None:
    board = a_signed_in_board(sign_in)
    _, request_id = _asks(board)

    page.goto(f"/b/{board.board_id}/")
    card = card_in(page, "To do", CARD)
    expect(card.locator("[data-waitbox]")).to_contain_text("Waiting on you")
    card.get_by_role("button", name="Send", exact=True).click()
    expect(card_in(page, "To do", CARD).locator("[data-waitbox]")).to_have_count(0)

    assert _answered(board, request_id) == ("approved", (), "")


def test_chooses_several_options_in_the_modal(page: Page, sign_in: Callable[[User], None]) -> None:
    """A is the recommended option, checked from the start; a second choice
    adds to it and tasks/choices.js names the count on the button. One
    choice replacing A is the server's form, proved by apps/tasks/test_views.py
    (K367)."""
    board = a_signed_in_board(sign_in)
    task_id, request_id = _asks(board, OPTIONS, multiple=True)

    _open_card(page, task_id)
    box = page.locator("#task-wait-slot [data-waitbox]")
    expect(box.get_by_role("checkbox")).to_have_count(3)
    box.locator("input[name=choices][value=C]").check()
    box.get_by_label("Note (optional)").fill("Go ahead.")
    box.get_by_role("button", name="Send 2 choices", exact=True).click()
    _expect_answered_in_the_modal(page, "Approved.")

    assert _answered(board, request_id) == ("approved", ("A", "C"), "Go ahead.")

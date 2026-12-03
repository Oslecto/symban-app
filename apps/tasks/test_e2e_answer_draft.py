"""The answer draft and the card's Draft chip in a real browser (K359.3,
Design on K359): the reply typed to an agent's approval request stays in
this browser until it is sent, and a card with any unsent draft says
"Draft" on the board, also when another tab wrote it. That it dies with its
request is a rule of core/static/js/drafts.js, proved by drafts.test.js."""

import re
from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Locator, Page, expect

from apps.agents.domain.actors import Actor
from apps.tasks._e2e_helpers import SignedInBoard, a_signed_in_board, card_in
from apps.tasks.usecases import request_approval

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

CARD = "Send the newsletter"
REPLY = "Wait for the legal review,\nthen send."


def _asks(board: SignedInBoard, task_id: int, event: str = "ask") -> int:
    return request_approval.execute(
        Actor.agent(board.agent_id),
        board.workspace_id,
        task_id,
        "Send the newsletter to 3,000 people?",
        "Send",
        f"e2e-{event}-{task_id}",
    ).id


def _reply(page: Page) -> Locator:
    return page.get_by_label("Your reply (optional)")


def _chip(page: Page, title: str) -> Locator:
    return card_in(page, "To do", title).get_by_text("Draft", exact=True)


def _open(page: Page, title: str) -> None:
    card_in(page, "To do", title).get_by_role("link", name=re.compile(title)).click()
    expect(page.locator("#task-modal-title")).to_contain_text(title)


def _close(page: Page) -> None:
    page.locator("#task-modal").get_by_role("link", name="Close").click()
    expect(page.locator("#task-modal")).to_be_hidden()


def test_the_reply_is_kept_until_it_is_sent_and_the_card_says_draft(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task(CARD)
    board.task("Plan the sprint")
    _asks(board, task_id)
    page.goto(f"/t/{task_id}/")

    _reply(page).fill(REPLY)
    expect(page.locator("#task-wait-slot [data-draft-hint]")).to_contain_text(
        "Draft saved in this browser"
    )
    _close(page)
    expect(_chip(page, CARD)).to_be_visible()
    expect(_chip(page, "Plan the sprint")).to_be_hidden()

    page.reload()
    expect(_chip(page, CARD)).to_be_visible()
    _open(page, CARD)
    expect(_reply(page)).to_have_value(REPLY)
    expect(page.locator("#task-wait-slot [data-draft-hint]")).to_contain_text("Draft restored")

    page.get_by_role("button", name="Reply").click()
    expect(page.locator("#task-timeline")).to_contain_text("Wait for the legal review")
    _close(page)
    expect(_chip(page, CARD)).to_be_hidden()
    page.reload()
    expect(_chip(page, CARD)).to_be_hidden()


def test_another_tab_s_draft_shows_on_the_card_without_touching_this_tab(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task(CARD)
    page.goto(f"/b/{board.board_id}/")
    expect(card_in(page, "To do", CARD)).to_be_visible()

    other = page.context.new_page()
    other.goto(f"/t/{task_id}/")
    other.get_by_label("Write a comment or update").fill("From the other tab.")
    expect(other.locator("#comment-form [data-draft-hint]")).to_contain_text("Draft saved")

    expect(_chip(page, CARD)).to_be_visible()
    other.locator("#comment-form [data-draft-hint]").get_by_role("button", name="Discard").click()
    expect(_chip(page, CARD)).to_be_hidden()
    other.close()

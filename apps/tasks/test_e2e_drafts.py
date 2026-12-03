"""The comment draft in a real browser (K359.1, Design on K359): what was
typed in a card's comment box and not posted stays in this browser, per
person and card, until it is posted or discarded. The store's own rules
(key, age, expiry, sign-out) are proved in core/static/js/drafts.test.js."""

import re
from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Locator, Page, expect

from apps.tasks._e2e_helpers import a_signed_in_board, card_in

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

THOUGHT = "The plan skips the migration step.\nStill reading section 3."


def _comment(page: Page) -> Locator:
    return page.get_by_label("Write a comment or update")


def _hint(page: Page) -> Locator:
    return page.locator("#comment-form [data-draft-hint]")


def _open_from_board(page: Page, title: str) -> None:
    card_in(page, "To do", title).get_by_role("link", name=re.compile(title)).click()
    expect(page.locator("#task-modal-title")).to_contain_text(title)


def _close(page: Page) -> None:
    page.locator("#task-modal").get_by_role("link", name="Close").click()
    expect(page.locator("#task-modal")).to_be_hidden()


def test_a_comment_draft_survives_closing_and_reloading_until_it_is_posted(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Review the plan")
    board.task("Ship the release")
    page.goto(f"/t/{task_id}/")

    _comment(page).fill(THOUGHT)
    expect(_hint(page)).to_have_text(re.compile(r"Draft saved in this browser\s*·\s*Discard"))

    # Closed and opened again from the board: the text is back, with its age.
    _close(page)
    _open_from_board(page, "Review the plan")
    expect(_comment(page)).to_have_value(THOUGHT)
    expect(_hint(page)).to_contain_text("Draft restored")
    expect(_hint(page)).to_contain_text("saved only in this browser")
    expect(page.locator("#task-modal-status")).to_have_text("Draft restored")

    # Another card has no draft of its own.
    _close(page)
    _open_from_board(page, "Ship the release")
    expect(_comment(page)).to_have_value("")
    expect(_hint(page)).to_be_hidden()

    # A reload of the first card's link restores it too.
    page.goto(f"/t/{task_id}/")
    page.reload()
    expect(_comment(page)).to_have_value(THOUGHT)
    expect(_hint(page)).to_contain_text("Draft restored")

    # Posting it clears the draft, also after a reload (K367: was its own test).
    page.get_by_role("button", name="Post").click()
    expect(page.locator("#task-timeline")).to_contain_text(THOUGHT.splitlines()[0])
    expect(_comment(page)).to_have_value("")

    page.reload()
    expect(_comment(page)).to_have_value("")
    expect(_hint(page)).to_be_hidden()


def test_discard_empties_the_box_and_undo_brings_it_back(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Review the plan")
    page.goto(f"/t/{task_id}/")

    _comment(page).fill(THOUGHT)
    _hint(page).get_by_role("button", name="Discard").click()
    expect(_comment(page)).to_have_value("")
    expect(_hint(page)).to_have_text(re.compile(r"Draft discarded\s*·\s*Undo"))
    expect(page.locator("#task-modal-status")).to_have_text("Draft discarded")

    _hint(page).get_by_role("button", name="Undo").click()
    expect(_comment(page)).to_have_value(THOUGHT)
    expect(_hint(page)).to_contain_text("Draft restored")

    _hint(page).get_by_role("button", name="Discard").click()
    expect(_comment(page)).to_have_value("")
    page.reload()
    expect(_comment(page)).to_have_value("")
    expect(_hint(page)).to_be_hidden()


def test_a_post_that_fails_keeps_the_draft(page: Page, sign_in: Callable[[User], None]) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Review the plan")
    page.goto(f"/t/{task_id}/")
    page.route("**/comments/", lambda route: route.fulfill(status=503, body="down"))

    _comment(page).fill(THOUGHT)
    page.get_by_role("button", name="Post").click()
    expect(page.get_by_role("alert").filter(has_text="Couldn't post the comment")).to_be_visible()

    page.unroute("**/comments/")
    page.reload()
    expect(_comment(page)).to_have_value(THOUGHT)


def test_signing_out_removes_the_persons_drafts(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    page.goto(f"/t/{board.task('Review the plan')}/")
    _comment(page).fill(THOUGHT)
    expect(_hint(page)).to_contain_text("Draft saved")
    _close(page)

    page.get_by_label(re.compile("^Account menu")).click()
    page.get_by_role("button", name="Sign out").click()
    expect(page).to_have_url(re.compile("/signed-out/"))

    left = page.evaluate("Object.keys(localStorage).filter((k) => k.startsWith('symban:draft:'))")
    assert left == []

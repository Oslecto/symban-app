"""A Markdown attachment beside the card in a real browser (K360.1, option A
of K360): from 1024px the .md opens to the right of the card and the comment
box stays pinned under the card, usable while the file is open; under
1024px the file is a sheet over the card, and "Comment" goes back to the
box. Closing, expanding or switching files never touches what was typed.
Any other file opening in the viewer over the card is
test_e2e_preview.py's (K308.2)."""

from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect

from apps.agents.domain.actors import Actor
from apps.tasks._e2e_helpers import a_signed_in_board
from apps.tasks.domain.attachments import UI_MAX_BYTES
from apps.tasks.usecases import add_attachment, list_activity

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

FILES = (
    ("plan.md", b"# Plan\n\nShip the **export** first.\n"),
    ("deploy.log", b"step one\n"),
    ("notes.md", b"# Notes\n\nThe second file.\n"),
)


def _a_card_with_files(sign_in: Callable[[User], None]) -> tuple[int, int, int]:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Review the plan")
    for name, content in FILES:
        add_attachment.execute(
            board.workspace_id,
            task_id,
            name,
            content,
            limit=UI_MAX_BYTES,
            actor=Actor.person(board.user.id),
        )
    return board.workspace_id, task_id, board.user.id


def _width(page: Page) -> int:
    return page.viewport_size["width"] if page.viewport_size else 0


def _settled(page: Page) -> None:
    page.locator("#task-modal").evaluate(
        "d => Promise.all(d.getAnimations({subtree: true}).map(a => a.finished))"
    )


@pytest.mark.both_widths
def test_reads_the_file_and_writes_the_comment_at_once(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    workspace_id, task_id, _ = _a_card_with_files(sign_in)
    page.goto(f"/t/{task_id}/")
    card = page.locator("#task-modal")
    box = card.get_by_label("Write a comment or update")
    expect(box).to_be_visible()

    card.locator("#attachments").get_by_role("link", name="plan.md").click()

    file = card.get_by_role("region", name="plan.md")
    expect(file.locator("strong")).to_have_text("export")
    expect(file.get_by_text("1 of 2", exact=True)).to_be_visible()
    _settled(page)
    if _width(page) >= 1024:
        # Side by side: the card, its comment box under it, and the file.
        expect(box).to_be_visible()
        pane, comment = file.bounding_box(), box.bounding_box()
        assert pane is not None and comment is not None
        assert comment["x"] + comment["width"] <= pane["x"]
    else:
        # A sheet over the card; "Comment" goes back to the box.
        pane = file.bounding_box()
        assert pane is not None
        assert (pane["x"], pane["width"]) == (0, _width(page))
        file.get_by_role("button", name="Comment").click()
        expect(file).to_be_hidden()
        expect(box).to_be_focused()

    box.fill("Looks right.")
    box.press("End")
    if _width(page) < 1024:
        card.locator("#attachments").get_by_role("link", name="plan.md").click()

    file.get_by_role("button", name="Next Markdown file").click()

    file = card.get_by_role("region", name="notes.md")
    expect(file.get_by_text("2 of 2", exact=True)).to_be_visible()
    expect(file.get_by_role("heading", name="Notes", exact=True)).to_be_visible()

    if _width(page) >= 1024:
        expand = file.get_by_role("button", name="Expand")
        expand.click()
        expect(expand).to_have_attribute("aria-pressed", "true")
        expect(card.locator("#task-modal-title")).to_be_hidden()
        expect(box).to_have_value("Looks right.")
        card.get_by_role("button", name="Show conversation").click()
        expect(card.locator("#task-modal-title")).to_be_visible()

    page.keyboard.press("Escape")

    expect(file).to_be_hidden()
    expect(card.locator("#task-modal-title")).to_be_visible()
    expect(card.locator("#attachments").get_by_role("link", name="notes.md")).to_be_focused()
    expect(box).to_have_value("Looks right.")

    card.get_by_role("button", name="Post").click()

    expect(card.locator("#task-timeline")).to_contain_text("Looks right.")
    texts = [entry.text for entry in list_activity.execute(workspace_id, task_id)]
    assert "Looks right." in texts


# Side by side from 1024px only; under it the sheet covers the box.
@pytest.mark.parametrize("browser_context_args", [1280], indirect=True, ids=["1280px"])
def test_posts_from_the_box_beside_the_file(page: Page, sign_in: Callable[[User], None]) -> None:
    workspace_id, task_id, _ = _a_card_with_files(sign_in)
    page.goto(f"/t/{task_id}/")
    card = page.locator("#task-modal")
    card.locator("#attachments").get_by_role("link", name="plan.md").click()
    file = card.get_by_role("region", name="plan.md")
    expect(file.locator("strong")).to_have_text("export")
    box = card.get_by_label("Write a comment or update")

    box.fill("Posted with the file open.")
    card.get_by_role("button", name="Post").click()

    expect(card.locator("#task-timeline")).to_contain_text("Posted with the file open.")
    expect(file).to_be_visible()
    # The fresh box comes back in the same place, empty and usable.
    expect(box).to_have_value("")
    pane, comment = file.bounding_box(), box.bounding_box()
    assert pane is not None and comment is not None
    assert comment["x"] + comment["width"] <= pane["x"]
    texts = [entry.text for entry in list_activity.execute(workspace_id, task_id)]
    assert "Posted with the file open." in texts


def test_nothing_moves_under_reduced_motion(page: Page, sign_in: Callable[[User], None]) -> None:
    _, task_id, _ = _a_card_with_files(sign_in)
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"/t/{task_id}/")
    card = page.locator("#task-modal")

    card.locator("#attachments").get_by_role("link", name="plan.md").click()

    file = card.get_by_role("region", name="plan.md")
    expect(file.locator("strong")).to_have_text("export")
    assert file.evaluate("f => getComputedStyle(f).animationName") == "none"


def test_focus_stays_in_the_sheet(page: Page, sign_in: Callable[[User], None]) -> None:
    # K360.1 review: under 1024px the card under the sheet kept its focus
    # stops, so Shift+Tab from "Comment" landed on a field hidden behind it.
    # The sheet is the phone's: this test runs at 360px only.
    _, task_id, _ = _a_card_with_files(sign_in)
    page.goto(f"/t/{task_id}/")
    card = page.locator("#task-modal")
    card.locator("#attachments").get_by_role("link", name="plan.md").click()
    file = card.get_by_role("region", name="plan.md")
    expect(file.locator("strong")).to_have_text("export")

    file.get_by_role("button", name="Comment").focus()
    for key in ["Shift+Tab"] * 6 + ["Tab"] * 12:
        page.keyboard.press(key)
        expect(file.locator(":focus")).to_have_count(1)

    file.get_by_role("button", name="Close file").click()
    # The card is usable again once the sheet is gone.
    card.get_by_label("Write a comment or update").focus()
    expect(card.get_by_label("Write a comment or update")).to_be_focused()

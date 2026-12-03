"""An attachment's preview over the card in a real browser (K308.2): Enter
on its name opens the viewer on top of the card, with focus on the file's
title; → shows the next file; Tab stays inside; Esc closes the viewer only
and gives focus back to the name of the file last shown. A .md opens beside
the card instead (K360.1, test_e2e_beside.py). An image uploaded into the
card's text opens the same viewer (K369)."""

import struct
import zlib
from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect

from apps.agents.domain.actors import Actor
from apps.tasks._e2e_helpers import a_signed_in_board
from apps.tasks.domain.attachments import UI_MAX_BYTES
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.usecases import add_attachment, update_task

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]


def a_png(side: int = 48) -> bytes:
    """A grey square the browser really draws: a click on it lands on it."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", side, side, 8, 0, 0, 0, 0)  # 8-bit greyscale
    rows = b"".join(b"\x00" + b"\x80" * side for _ in range(side))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


@pytest.mark.both_widths
def test_previews_files_over_the_card_with_the_keyboard(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Write the brief")
    for name, content in (
        ("notes.txt", b"The launch plan.\n"),
        ("deploy.log", b"step one\nstep two\n"),
    ):
        add_attachment.execute(
            board.workspace_id,
            task_id,
            name,
            content,
            limit=UI_MAX_BYTES,
            actor=Actor.person(board.user.id),
        )
    page.goto(f"/t/{task_id}/")
    card = page.locator("#task-modal")
    expect(card.locator("#task-modal-title")).to_be_visible()
    viewer = page.get_by_role("dialog", name="notes.txt")

    card.locator("#attachments").get_by_role("link", name="notes.txt").press("Enter")

    expect(viewer).to_be_visible()
    expect(page.locator("#preview-title")).to_be_focused()
    expect(viewer.locator(".preview-line")).to_have_text(["The launch plan."])
    expect(viewer.get_by_text("1 of 2", exact=True)).to_be_visible()
    width = page.viewport_size["width"] if page.viewport_size else 0
    # Measured at rest: the 200 ms opening scales it from .97.
    viewer.evaluate("v => Promise.all(v.getAnimations({subtree: true}).map(a => a.finished))")
    box = viewer.bounding_box()
    assert box is not None
    if width < 640:
        assert (box["width"], box["x"]) == (width, 0)  # full screen on a phone
    else:
        assert box["width"] <= 1040

    page.keyboard.press("ArrowRight")

    viewer = page.get_by_role("dialog", name="deploy.log")
    expect(viewer).to_be_visible()
    expect(page.locator("#preview-title")).to_be_focused()
    expect(viewer.get_by_text("2 of 2", exact=True)).to_be_visible()
    expect(viewer.locator(".preview-line")).to_have_text(["step one", "step two"])

    # Tab goes round the viewer's controls and never reaches the card.
    for _ in range(12):
        page.keyboard.press("Tab")
        expect(viewer.locator(":focus")).to_have_count(1)

    page.keyboard.press("Escape")

    expect(viewer).to_be_hidden()
    expect(card.locator("#task-modal-title")).to_be_visible()
    expect(card.locator("#attachments").get_by_role("link", name="deploy.log")).to_be_focused()


def test_nothing_moves_under_reduced_motion(page: Page, sign_in: Callable[[User], None]) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Write the brief")
    add_attachment.execute(
        board.workspace_id,
        task_id,
        "notes.txt",
        b"Plan.\n",
        limit=UI_MAX_BYTES,
        actor=Actor.person(board.user.id),
    )
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"/t/{task_id}/")
    card = page.locator("#task-modal")
    name = card.locator("#attachments").get_by_role("link", name="notes.txt")
    viewer = page.get_by_role("dialog", name="notes.txt")
    animations = "v => v.getAnimations({subtree: true}).length"

    name.click()

    expect(viewer).to_be_visible()
    assert viewer.evaluate(animations) == 0
    page.keyboard.press("Escape")
    expect(viewer).to_be_hidden()
    expect(name).to_be_focused()


def test_back_closes_the_viewer_with_the_card(page: Page, sign_in: Callable[[User], None]) -> None:
    # K308.2 review: Back closed the card and left the viewer alone over the
    # board, and the next Esc sent focus to the page's body.
    board = a_signed_in_board(sign_in)
    task_id = board.task("Write the brief")
    for name in ("notes.txt", "b.txt", "c.txt"):
        add_attachment.execute(
            board.workspace_id,
            task_id,
            name,
            b"Plan.\n",
            limit=UI_MAX_BYTES,
            actor=Actor.person(board.user.id),
        )
    page.goto(f"/b/{board.board_id}/")
    page.locator(f'[data-task-link="{task_id}"]').first.click()
    card = page.locator("#task-modal")
    expect(card.locator("#task-modal-title")).to_be_visible()
    viewer = page.get_by_role("dialog", name="notes.txt")
    card.locator("#attachments").get_by_role("link", name="notes.txt").click()
    expect(viewer).to_be_visible()
    # Two presses before the first file has come: both count (queued).
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    expect(
        page.get_by_role("dialog", name="c.txt").get_by_text("3 of 3", exact=True)
    ).to_be_visible()

    page.go_back()

    expect(page).to_have_url(f"{page.url.split('/b/')[0]}/b/{board.board_id}-launch/")
    expect(card).to_have_count(0)
    expect(page.locator("#attachment-viewer")).to_be_hidden()
    expect(page.locator(f'[data-task-link="{task_id}"]').first).to_be_focused()


@pytest.mark.both_widths
def test_an_image_in_the_description_opens_the_viewer(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Write the brief")
    actor = Actor.person(board.user.id)
    shot = add_attachment.execute(
        board.workspace_id, task_id, "shot.png", a_png(), limit=UI_MAX_BYTES, actor=actor
    )
    add_attachment.execute(
        board.workspace_id, task_id, "notes.txt", b"Plan.\n", limit=UI_MAX_BYTES, actor=actor
    )
    update_task.execute(
        board.workspace_id, task_id, TaskEdit(description=f"See {shot.markdown}"), actor=actor
    )
    page.goto(f"/t/{task_id}/")
    card = page.locator("#task-modal")
    image = card.locator("#task-description-body a:has(img)")
    viewer = page.get_by_role("dialog", name="shot.png")

    image.click()

    expect(viewer).to_be_visible()
    expect(page.locator("#preview-title")).to_be_focused()
    expect(viewer.get_by_text("1 of 2", exact=True)).to_be_visible()
    assert len(page.context.pages) == 1  # no new tab

    page.keyboard.press("Escape")

    expect(viewer).to_be_hidden()
    expect(card.locator("#task-modal-title")).to_be_visible()
    expect(image).to_be_focused()

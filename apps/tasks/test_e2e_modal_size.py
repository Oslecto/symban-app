"""The card's dialog size in a real browser (K363, option B, the owner on request
372): from 640px it fills the window minus 16px on each side, the same box as
a .md open beside the card (K360.1), so opening one does not move it; at
360px it is the whole screen. The description's text takes the column's
whole width (K385, the owner); Esc still closes it."""

from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect

from apps.agents.domain.actors import Actor
from apps.boards.domain.links import board_path
from apps.tasks._e2e_helpers import a_signed_in_board, card_in
from apps.tasks.domain.attachments import UI_MAX_BYTES
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import add_attachment, create_task

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

MARGIN = 16
LONG_LINE = " ".join(["The export ships first and the import waits for it."] * 6)


def _viewport(page: Page) -> tuple[int, int]:
    size = page.viewport_size
    assert size is not None
    return size["width"], size["height"]


def _box(page: Page) -> tuple[int, int, int, int]:
    page.locator("#task-modal").evaluate(
        "d => Promise.allSettled(d.getAnimations({subtree: true}).map(a => a.finished))"
    )
    box = page.locator("#task-modal").bounding_box()
    assert box is not None
    return round(box["x"]), round(box["y"]), round(box["width"]), round(box["height"])


@pytest.mark.both_widths
def test_fills_the_window_and_its_text_the_column(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = create_task.execute(
        board.workspace_id,
        board.column_id("To do"),
        TaskData(title="Ship the export", description=LONG_LINE),
        actor=Actor.person(board.user.id),
    ).id
    add_attachment.execute(
        board.workspace_id,
        task_id,
        "plan.md",
        b"# Plan\n\nShip the export first.\n",
        limit=UI_MAX_BYTES,
        actor=Actor.person(board.user.id),
    )
    page.goto(board_path(board.board_id, "Launch"))
    card_in(page, "To do", "Ship the export").get_by_role("link", name="Ship the export").click()
    dialog = page.locator("#task-modal")
    expect(dialog.locator("#task-modal-title")).to_be_visible()
    width, height = _viewport(page)

    if width < 640:
        assert _box(page) == (0, 0, width, height)
    else:
        whole = (MARGIN, MARGIN, width - 2 * MARGIN, height - 2 * MARGIN)
        assert _box(page) == whole
        # K385: the text fills the description box, minus its padding.
        paragraph = dialog.locator("#task-description-body p").first
        body_width = dialog.locator("#task-description-body").evaluate(
            "el => { const s = getComputedStyle(el);"
            " return el.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight); }"
        )
        p_box = paragraph.bounding_box()
        assert p_box is not None
        assert abs(p_box["width"] - body_width) <= 1
        # Details rail at 280px.
        rail = dialog.get_by_role("complementary", name="Task details").bounding_box()
        assert rail is not None and rail["width"] == 280
        # A .md beside the card (K360.1) keeps the same box: no jump.
        dialog.locator("#attachments").get_by_role("link", name="plan.md").click()
        expect(dialog.get_by_role("region", name="plan.md")).to_be_visible()
        assert _box(page) == whole
        dialog.get_by_role("region", name="plan.md").get_by_role(
            "button", name="Close file"
        ).click()
        expect(dialog.get_by_role("region", name="plan.md")).to_be_hidden()

    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()

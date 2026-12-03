"""A board in a real browser (K278.1): create it, add a column and a card,
then move the card to the new column and find it there after a reload."""

import re
from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Locator, Page, expect

from apps.workspaces._accept_helpers import a_user, own_workspace

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

CARD = "Write the brief"


def _column(page: Page, name: str) -> Locator:
    return page.locator("section[data-column]").filter(
        has=page.locator("[data-column-name]", has_text=re.compile(f"^{name}$"))
    )


def _card_in(page: Page, column: str) -> Locator:
    return _column(page, column).locator("ol[data-cards] > li", has_text=CARD)


def _board_with_a_card(page: Page, sign_in: Callable[[User], None]) -> None:
    """Through the UI: a new Blank board, a "Review" column at its end and a
    card in "To do"."""
    user = a_user()
    own_workspace(user)
    sign_in(user)

    page.goto("/boards/new/")
    page.get_by_label("Name").fill("Launch")
    page.locator("label.template-card", has_text="Blank").click()
    page.get_by_role("button", name="Create board").click()
    expect(page).to_have_url(re.compile(r"/b/\d+-launch/$"))
    _expect_the_setup_banner_not_the_popover(page)

    page.get_by_text("+ Column").click()
    page.get_by_label("Column name").fill("Review")
    page.get_by_role("button", name="Add column").click()
    expect(_column(page, "Review")).to_be_visible()

    todo = _column(page, "To do")
    todo.get_by_text("+ Add task").click()
    todo.get_by_label("Title of the new task").fill(CARD)
    todo.get_by_label("Title of the new task").press("Enter")
    expect(_card_in(page, "To do")).to_be_visible()


def _expect_the_setup_banner_not_the_popover(page: Page) -> None:
    """A board created from the form opens the agents popover once, 300 ms
    after load (boards/agents_chip.js), and below 640px it covers the top of
    the board (the K278.1 flake). But it opens only when its chip is on
    screen: in a workspace where no agent has written yet, the setup banner
    (K320) stands in for the "Agents off" chip, so the popover never opens
    and nothing covers the board."""
    expect(page.get_by_role("region", name="Finish setup")).to_be_visible()
    expect(page.locator("#agents-chip")).to_be_hidden()
    expect(page.locator("#agents-pop")).to_be_hidden()


def _drag(page: Page, source: Locator, target: Locator) -> None:
    """Press on the card, move over the list in steps and let go: a person's
    drag, which SortableJS follows (drag_to's checks trip on the sticky
    header while Sortable scrolls the board).

    K422: Sortable takes a drag only on its next timer tick after the
    browser's dragstart (`_dragStarted`, which gives the card drag.js's
    ghostClass, opacity-40); until then it ignores every dragover.
    Playwright sends the whole move and the drop within milliseconds, and
    on a busy renderer they ran ahead of that tick: the card was dropped
    where it was and nothing was saved. So a short nudge starts the drag,
    and the move waits for Sortable to hold the card, then for the card to
    be in the target list, before letting go."""
    start, end = source.bounding_box(), target.bounding_box()
    assert start is not None
    assert end is not None
    x, y = start["x"] + start["width"] / 2, start["y"] + start["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 10, y, steps=2)
    expect(source).to_have_class(re.compile(r"\bopacity-40\b"))
    page.mouse.move(end["x"] + end["width"] / 2, end["y"] + end["height"] / 2, steps=20)
    expect(target.locator(":scope > li.opacity-40")).to_have_count(1)
    page.mouse.up()


def _expect_moved_after_reload(page: Page) -> None:
    """The board as the server renders it on reload, read at once: waiting
    would let the live updates (tasks/live.js) bring in a move saved after
    the reload, and a move lost on reload would pass."""
    page.reload()
    assert _card_in(page, "Review").count() == 1
    assert _card_in(page, "To do").count() == 0


@pytest.mark.both_widths
def test_creates_a_board_column_and_card_then_moves_it_with_move_to(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    """The card modal's "Move to": the way on a phone and by keyboard."""
    _board_with_a_card(page, sign_in)

    _card_in(page, "To do").get_by_role("link", name=CARD).click()
    page.get_by_label("Move to").select_option(label="Review")
    page.get_by_role("button", name="Move", exact=True).click()
    expect(page.locator("#task-column-name")).to_have_text("Review")

    _expect_moved_after_reload(page)


@pytest.mark.parametrize("browser_context_args", [1280], indirect=True, ids=["1280px"])
def test_drags_a_card_to_another_column(page: Page, sign_in: Callable[[User], None]) -> None:
    """Drag and drop is the mouse's way; on a phone it is "Move to" above."""
    _board_with_a_card(page, sign_in)

    _drag(page, _card_in(page, "To do"), _column(page, "Review").locator("ol[data-cards]"))
    # drag.js moves the card at once and only announces the move once the
    # server has saved it: wait for that, or the reload cuts the POST short.
    expect(page.locator("#board-status")).to_have_text(
        re.compile(f"^Moved “.*{CARD}” to Review\\.$")
    )

    _expect_moved_after_reload(page)

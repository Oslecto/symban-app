"""The column menu ("⋯") in a real browser (K351): opened from the
keyboard on the first and on the last column, the whole panel is on screen,
inside the board's sideways scroll and the viewport. The panel used to hang
256px to the left of its button, so the first column's lost its left side
(Name, Move left) past the edge of the board's scroll."""

from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Locator, Page, expect

from apps.tasks._e2e_helpers import a_signed_in_board, column

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

# A rectangle as getBoundingClientRect gives it.
Box = dict[str, float]


def _rect(target: Locator, script: str) -> Box:
    box: Box = target.evaluate(script)
    return box


def _visible_area(page: Page) -> Box:
    """What of the board shows: <main>'s box without its scrollbars, cut to
    the viewport."""
    return _rect(
        page.locator("#board"),
        """el => {
            const r = el.getBoundingClientRect();
            return {
                left: Math.max(r.left + el.clientLeft, 0),
                top: Math.max(r.top + el.clientTop, 0),
                right: Math.min(r.left + el.clientLeft + el.clientWidth, window.innerWidth),
                bottom: Math.min(r.top + el.clientTop + el.clientHeight, window.innerHeight),
            };
        }""",
    )


def _expect_menu_on_screen(page: Page, name: str) -> None:
    """Opens the column's menu with the keyboard, finds its panel whole in
    the visible area, then closes it with Esc."""
    menu = column(page, name).locator("details[data-column-menu]")
    button = menu.get_by_label(f"Column actions: {name}")
    button.focus()
    page.keyboard.press("Enter")
    panel = menu.locator(":scope > div")
    expect(panel).to_be_visible()

    page.keyboard.press("Tab")
    expect(menu.get_by_label("Name")).to_be_focused()

    box = _rect(panel, "el => el.getBoundingClientRect().toJSON()")
    area = _visible_area(page)
    assert area["left"] <= box["left"], f"{name}: panel cut on the left ({box} in {area})"
    assert box["right"] <= area["right"], f"{name}: panel cut on the right ({box} in {area})"
    assert area["top"] <= box["top"], f"{name}: panel cut at the top ({box} in {area})"
    assert box["bottom"] <= area["bottom"], f"{name}: panel cut at the bottom ({box} in {area})"

    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()
    expect(button).to_be_focused()


@pytest.mark.both_widths
def test_first_and_last_column_menus_open_whole(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    page.goto(f"/b/{board.board_id}/")
    expect(column(page, "Done")).to_be_visible()

    page.locator("#board").evaluate("el => { el.scrollLeft = 0; }")
    _expect_menu_on_screen(page, "To do")

    page.locator("#board").evaluate("el => { el.scrollLeft = el.scrollWidth; }")
    _expect_menu_on_screen(page, "Done")

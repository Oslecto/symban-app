"""A board card's link chip in a real browser (K347): at the very end of its
row of chips, hover and keyboard focus keep its box, so it neither jumps to
the next row nor flickers between the two; a click still opens the link in
a new tab and the rest of the card still opens the card (K270)."""

import re
from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Locator, Page, Request, expect

from apps.agents.domain.actors import Actor
from apps.boards.domain.card_fields import FieldInput
from apps.tasks._e2e_helpers import a_signed_in_board, card_in
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.usecases import update_task

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

SPEC_URL = "https://example.com/spec"
MR_URL = "https://gitlab.com/acme/shop/-/merge_requests/30909"

# Narrows the chip's row so it ends exactly where the chip ends: the chip
# fits at rest, and one more pixel would push it to the next row.
PIN_TO_ROW_END = """chip => {
  const row = chip.parentElement;
  row.style.width = `${chip.getBoundingClientRect().right - row.getBoundingClientRect().left}px`;
}"""


def _box(chip: Locator) -> dict[str, float]:
    box = chip.bounding_box()
    assert box is not None
    return {"x": box["x"], "y": box["y"], "width": box["width"]}


def _matches(chip: Locator, selector: str) -> bool:
    return bool(chip.evaluate("(chip, selector) => chip.matches(selector)", selector))


def _requests_of(page: Page) -> list[Request]:
    """Every request the page starts from now on. Hovering and focusing a
    card reads its task ahead (tasks/modal.js) and the open card reads its
    live state: the test waits for them all before it ends, since one still
    running on the server when the tables are emptied deadlocked the
    teardown (K347, 1 run in 7)."""
    started: list[Request] = []

    def started_one(request: Request) -> None:
        started.append(request)

    page.on("request", started_one)
    return started


def _wait_for_answers(requests: list[Request]) -> None:
    for request in list(requests):
        response = request.response()
        if response is not None:
            response.finished()


@pytest.mark.both_widths
def test_a_link_chip_at_the_end_of_its_row_keeps_its_box_on_hover_and_focus(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    fields = (
        FieldInput(name="Spec", type="url", key="spec", on_card=True),
        FieldInput(name="Merge request", type="url", key="mr", on_card=True),
    )
    board = a_signed_in_board(sign_in, fields=fields)
    task_id = board.task("Ship it")
    edit = TaskEdit(fields={"spec": SPEC_URL, "mr": MR_URL})
    update_task.execute(board.workspace_id, task_id, edit, actor=Actor.person(board.user.id))
    # The chip's page is GitLab's: answered here, nothing leaves the machine.
    page.context.route(f"{MR_URL}*", lambda route: route.fulfill(body="<title>MR</title>"))
    page.goto(f"/b/{board.board_id}/")
    requests = _requests_of(page)

    card = card_in(page, "To do", "Ship it")
    spec = card.get_by_role("link", name=re.compile(r"^Spec example\.com"))
    chip = card.get_by_role("link", name=re.compile(r"^Merge request MR !30909"))
    expect(chip).to_be_visible()
    chip.evaluate(PIN_TO_ROW_END)
    rest = _box(chip)
    assert rest["y"] == _box(spec)["y"], "the chip shares its row with the one before it"
    arrow = chip.locator(".chip-ext")

    chip.focus()
    assert _matches(chip, ":focus-visible")
    expect(arrow).to_have_css("opacity", "1")
    assert _box(chip) == rest
    chip.blur()
    expect(arrow).to_have_css("opacity", "0")

    chip.hover()
    expect(arrow).to_have_css("opacity", "1")
    assert _box(chip) == rest
    assert _matches(chip, ":hover"), "the pointer still rests on the chip"

    with page.context.expect_page() as opened:
        chip.click()
    tab = opened.value
    tab.wait_for_load_state()
    assert tab.url == MR_URL
    tab.close()
    card.get_by_text("Ship it").click()
    expect(page.locator("#task-modal-title")).to_contain_text("Ship it")
    _wait_for_answers(requests)

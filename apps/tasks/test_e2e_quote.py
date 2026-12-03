"""Quoting a Markdown file beside the card into the comment (K360.2): select
text in the file and Quote (the floating button from 1024px, "Quote
selection" on the sheet under it), or pick blocks with the arrow keys and
press Q; "Quote diagram" quotes a Mermaid diagram's source. Each quote goes
in at the caret as plain Markdown, "In `<file>`:" and "> " lines, and the
comment is posted once with every quote in it."""

from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Locator, Page, expect

from apps.agents.domain.actors import Actor
from apps.tasks._e2e_helpers import a_signed_in_board, serve_mermaid
from apps.tasks.domain.attachments import UI_MAX_BYTES
from apps.tasks.usecases import add_attachment, list_activity

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

PLAN = b"""# Plan

Ship the export first.

- Keep the separator.
- Cap at 5000 rows.

```mermaid
graph TD
  A --> B
```
"""


def _width(page: Page) -> int:
    return page.viewport_size["width"] if page.viewport_size else 0


def _open_plan(page: Page, sign_in: Callable[[User], None]) -> tuple[int, int, Locator]:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Review the plan")
    add_attachment.execute(
        board.workspace_id,
        task_id,
        "plan.md",
        PLAN,
        limit=UI_MAX_BYTES,
        actor=Actor.person(board.user.id),
    )
    page.goto(f"/t/{task_id}/")
    card = page.locator("#task-modal")
    card.locator("#attachments").get_by_role("link", name="plan.md").click()
    file = card.get_by_role("region", name="plan.md")
    expect(file.get_by_text("Ship the export first.")).to_be_visible()
    return board.workspace_id, task_id, file


def _quote(page: Page, file: Locator) -> None:
    """The way a person quotes the selection at this width."""
    if _width(page) >= 1024:
        file.get_by_role("button", name="Quote", exact=True).click()
    else:
        file.get_by_role("button", name="Quote selection").click()
        expect(file.get_by_text("Quoted in your comment", exact=True)).to_be_visible()


def _back_to_the_box(page: Page, file: Locator, box: Locator) -> None:
    if _width(page) < 1024:
        file.get_by_role("button", name="Comment").click()
    expect(box).to_be_focused()


@pytest.mark.both_widths
def test_quotes_two_excerpts_and_posts_them_once(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    workspace_id, task_id, file = _open_plan(page, sign_in)
    card = page.locator("#task-modal")
    box = card.get_by_label("Write a comment or update")
    page.evaluate(
        """() => { window.inputs = 0; document.addEventListener('input', (e) => {
            if (e.target.id === 'comment-text') window.inputs += 1; }, true); }"""
    )

    file.get_by_text("Ship the export first.").select_text()
    _quote(page, file)

    # The draft of K359 listens for `input`: a quote is typed text too.
    assert page.evaluate("() => window.inputs") == 1
    if _width(page) >= 1024:
        expect(box).to_be_focused()
        page.keyboard.type("Agreed.")
    file.get_by_text("Cap at 5000 rows.").select_text()
    _quote(page, file)
    if _width(page) < 1024:
        expect(file.get_by_role("button", name="Comment")).to_contain_text("2")
    _back_to_the_box(page, file, box)
    page.keyboard.type("Why 5000?")

    if _width(page) >= 1024:
        expected = (
            "In `plan.md`:\n> Ship the export first.\n\nAgreed.\n\n"
            "In `plan.md`:\n> Cap at 5000 rows.\n\nWhy 5000?"
        )
    else:
        expected = (
            "In `plan.md`:\n> Ship the export first.\n\n"
            "In `plan.md`:\n> Cap at 5000 rows.\n\nWhy 5000?"
        )
    expect(box).to_have_value(expected)

    card.get_by_role("button", name="Post").click()

    expect(card.locator("#task-timeline blockquote")).to_have_count(2)
    texts = [entry.text for entry in list_activity.execute(workspace_id, task_id)]
    assert expected in texts


@pytest.mark.both_widths
def test_quotes_blocks_with_the_keyboard_and_a_diagram_by_its_source(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    serve_mermaid(page)
    _, _, file = _open_plan(page, sign_in)
    box = page.locator("#task-modal").get_by_label("Write a comment or update")
    diagram = file.get_by_role("region", name="Diagram")
    expect(diagram.locator("svg")).to_have_count(1)
    body = file.get_by_role("region", name="File content")

    body.focus()
    page.keyboard.press("ArrowDown")  # the title
    page.keyboard.press("Escape")  # clears the block, keeps the file
    expect(file).to_be_visible()
    expect(file.locator("[data-quote-block]")).to_have_count(0)
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Shift+ArrowDown")
    expect(file.locator("[data-quote-block]")).to_have_count(2)
    page.keyboard.press("q")

    expect(page.get_by_text("Quoted in your comment.", exact=True)).to_be_attached()
    diagram.hover()
    file.get_by_role("button", name="Quote diagram").click()
    _back_to_the_box(page, file, box)

    expect(box).to_have_value(
        "In `plan.md`:\n> Ship the export first.\n>\n> Keep the separator.\n\n"
        "In `plan.md`:\n> ```mermaid\n> graph TD\n>   A --> B\n> ```\n\n"
    )

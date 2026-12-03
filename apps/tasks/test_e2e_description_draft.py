"""The description draft in a real browser (K359.2, option B approved by
the owner on request 361): an unsaved description edit stays in this browser;
the card reopens in read mode with a notice to continue or discard it, Esc
and Cancel discard it with Undo, and a description changed by someone else
since the draft says so before the draft can replace it. When a draft is
already saved or out of date is core/static/js/drafts.test.js's (K367)."""

import re
from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Locator, Page, expect

from apps.agents.domain.actors import Actor
from apps.tasks._e2e_helpers import SignedInBoard, a_signed_in_board
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.usecases import update_task

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

SAVED = "Ship on Monday."
DRAFT = "Ship on Monday, after the migration dry run."


def _a_card(page: Page, board: SignedInBoard) -> int:
    task_id = board.task("Write the brief")
    _set_description(board, task_id, SAVED)
    page.goto(f"/t/{task_id}/")
    return task_id


def _set_description(board: SignedInBoard, task_id: int, text: str) -> None:
    update_task.execute(
        board.workspace_id, task_id, TaskEdit(description=text), actor=Actor.person(board.user.id)
    )


def _field(page: Page) -> Locator:
    return page.locator("#task-description-field")


def _editor(page: Page) -> Locator:
    return page.get_by_label("Description (Markdown)")


def _notice(page: Page) -> Locator:
    return _field(page).locator("[data-draft-notice]")


def _type_a_draft(page: Page) -> None:
    _field(page).get_by_role("button", name="Edit description").click()
    _editor(page).fill(DRAFT)
    expect(_field(page).locator("[data-draft-hint]")).to_contain_text("Draft saved in this browser")


def _reload_with_the_editor_open(page: Page) -> None:
    """Leaving the page with the editor open may save it (inline_edit.js
    saves on leaving the field) or not, depending on the browser and the
    load: the save is made not to land, so the draft is what is left, the
    case this card is about (the page closed before the save got through)."""
    page.route("**/edit/", lambda route: route.abort())
    page.reload()
    expect(page.locator("#task-description-field")).to_be_visible()
    page.unroute("**/edit/")


def test_reopens_in_read_mode_with_the_draft_to_continue(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    _a_card(page, board)
    expect(_field(page)).to_contain_text("Esc cancels and discards the draft")
    _type_a_draft(page)

    _reload_with_the_editor_open(page)
    expect(page.locator("#task-description-body")).to_have_text(SAVED)
    expect(_editor(page)).to_be_hidden()
    expect(_notice(page)).to_contain_text("Unsaved draft from just now, only in this browser.")

    _notice(page).get_by_role("button", name="Continue editing").click()
    expect(_editor(page)).to_have_value(DRAFT)
    expect(_editor(page)).to_be_focused()
    expect(_notice(page)).to_be_hidden()
    _editor(page).press("Control+Enter")
    expect(page.locator("#task-description-body")).to_have_text(DRAFT)

    page.reload()
    expect(page.locator("#task-description-body")).to_have_text(DRAFT)
    expect(_notice(page)).to_be_hidden()


def test_esc_cancels_and_discards_the_draft_with_undo(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    _a_card(page, board)
    _type_a_draft(page)

    _editor(page).press("Escape")
    expect(_editor(page)).to_be_hidden()
    expect(page.locator("#task-modal")).to_be_visible()
    expect(page.locator("#task-description-body")).to_have_text(SAVED)
    expect(_notice(page)).to_have_text(re.compile(r"Draft discarded\s*·\s*Undo"))

    _notice(page).get_by_role("button", name="Undo").click()
    expect(_notice(page)).to_contain_text("Unsaved draft")
    page.reload()
    expect(_notice(page)).to_contain_text("Unsaved draft")

    # Cancel does the same.
    _notice(page).get_by_role("button", name="Continue editing").click()
    _field(page).get_by_role("button", name="Cancel").click()
    expect(_notice(page)).to_have_text(re.compile(r"Draft discarded\s*·\s*Undo"))
    _notice(page).get_by_role("button", name="Undo").click()
    expect(_notice(page)).to_contain_text("Unsaved draft")

    # And so does Discard draft in the notice, for good once Undo is gone.
    _notice(page).get_by_role("button", name="Discard draft").click()
    expect(_notice(page)).to_have_text(re.compile(r"Draft discarded\s*·\s*Undo"))
    page.reload()
    expect(page.locator("#task-description-body")).to_have_text(SAVED)
    expect(_notice(page)).to_be_hidden()


def test_a_description_changed_since_the_draft_is_shown_before_replacing_it(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = _a_card(page, board)
    _type_a_draft(page)
    # After the reload the editor is closed: leaving again saves nothing.
    _reload_with_the_editor_open(page)
    expect(_notice(page)).to_contain_text("Unsaved draft")
    page.goto("about:blank")
    _set_description(board, task_id, "Ship on Tuesday: Monday is a holiday.")

    page.goto(f"/t/{task_id}/")
    expect(_notice(page)).to_contain_text("The description changed since your draft.")
    expect(_notice(page)).to_contain_text("Saving it replaces the latest version.")
    latest = _notice(page).get_by_role("button", name="Show latest")
    latest.click()
    expect(_notice(page).get_by_role("button", name="Hide latest")).to_have_attribute(
        "aria-expanded", "true"
    )
    expect(_notice(page)).to_contain_text("Ship on Tuesday: Monday is a holiday.")

    _notice(page).get_by_role("button", name="Continue my draft").click()
    expect(_editor(page)).to_have_value(DRAFT)
    # Still said while editing, so Save is a choice made knowing it.
    expect(_notice(page)).to_contain_text("The description changed since your draft.")
    expect(_notice(page).get_by_role("button", name="Continue my draft")).to_be_hidden()
    # Leave the editor closed: leaving the page with it open would save it,
    # and that request would race the end of the test.
    _editor(page).press("Escape")
    expect(_notice(page)).to_have_text(re.compile(r"Draft discarded\s*·\s*Undo"))


def test_a_draft_ending_in_a_line_break_that_was_saved_is_not_a_conflict(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    # Review of K359.2: the server strips the description, so a draft typed
    # with a trailing Enter and saved on leaving came back as a false
    # conflict, with the person's own text as "latest". The rule (a draft
    # equal to the saved text is dropped) is drafts.test.js's; this is the
    # card opening on such a draft.
    board = a_signed_in_board(sign_in)
    task_id = _a_card(page, board)
    _field(page).get_by_role("button", name="Edit description").click()
    _editor(page).fill(DRAFT + "\n")
    expect(_field(page).locator("[data-draft-hint]")).to_contain_text("Draft saved")
    _reload_with_the_editor_open(page)
    # What the save on leaving stores when it lands.
    _set_description(board, task_id, DRAFT + "\n")

    page.reload()
    expect(page.locator("#task-description-body")).to_have_text(DRAFT)
    expect(_notice(page)).to_be_hidden()
    key = f"symban:draft:v1:{board.user.pk}:{task_id}:description"
    assert page.evaluate("(key) => localStorage.getItem(key)", key) is None

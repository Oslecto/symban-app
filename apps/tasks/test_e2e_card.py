"""The open card in a real browser (K278.2): its title, description and a
field open in read mode, Save keeps a change (still there after a reload),
Cancel and Esc drop one (K268); a link field reads as its chip (K270), which
apps/tasks/test_e2e_field_chips.py opens in a new tab."""

import re
from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect

from apps.boards.domain.card_fields import FieldInput
from apps.tasks._e2e_helpers import a_signed_in_board

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

PR_URL = "https://github.com/Oslecto/symban-app/pull/339"


def _open_card(page: Page, task_id: int) -> None:
    """The card's deep link: the board, with the card open over it."""
    page.goto(f"/t/{task_id}/")
    expect(page.locator("#task-modal-title")).to_be_visible()


def _saves_in_the_timeline(page: Page, change: str) -> None:
    """The timeline as the server renders it holds one save of `change`: a
    Cancel or an Esc that saved would add a second one, even when a later
    Save put the same value back on screen."""
    entries = page.locator("#task-timeline > li", has_text=change)
    assert entries.count() == 1, entries.all_inner_texts()


def test_edits_the_title_and_description_with_save_and_cancel(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    _open_card(page, board.task("Write the brief"))
    title = page.locator("#task-modal-title")
    description = page.locator("#task-description-field")

    # The title: Esc drops what was typed, Enter saves.
    title.get_by_role("button").click()
    page.get_by_label("Task title").fill("Dropped title")
    page.get_by_label("Task title").press("Escape")
    expect(title).to_contain_text("Write the brief")
    title.get_by_role("button").click()
    page.get_by_label("Task title").fill("Write the launch brief")
    page.get_by_label("Task title").press("Enter")
    expect(page.locator("#task-modal-status")).to_have_text(re.compile(r"\S"))
    expect(title).to_contain_text("Write the launch brief")

    # The description: read mode with Edit; Cancel drops, Save keeps.
    expect(description.locator("[data-read]")).to_be_visible()
    description.get_by_role("button", name="Edit description").click()
    page.get_by_label("Description (Markdown)").fill("Dropped text")
    description.get_by_role("button", name="Cancel").click()
    expect(page.get_by_label("Description (Markdown)")).to_be_hidden()
    expect(description.locator("[data-read]")).not_to_contain_text("Dropped text")
    description.get_by_role("button", name="Edit description").click()
    page.get_by_label("Description (Markdown)").fill("For the **launch** on Monday.")
    description.get_by_role("button", name="Save").click()
    expect(page.locator("#task-description-body")).to_have_text("For the launch on Monday.")

    page.reload()
    expect(title).to_contain_text("Write the launch brief")
    expect(page.locator("#task-description-body")).to_have_text("For the launch on Monday.")
    expect(page.locator("#task-description-body strong")).to_have_text("launch")
    _saves_in_the_timeline(page, "renamed this to")
    _saves_in_the_timeline(page, "edited the description")


def test_edits_a_link_field_that_reads_as_its_chip(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in, fields=(FieldInput(name="PR link", type="url"),))
    _open_card(page, board.task("Ship it"))
    field = page.locator("[data-card-field]", has=page.get_by_text("PR link", exact=True))
    read = field.locator("[data-field-read]")

    expect(read).to_have_text("Empty")
    field.get_by_role("button", name="Edit PR link").click()
    field.get_by_role("textbox").fill("https://example.com/dropped")
    field.get_by_role("button", name="Cancel").click()
    expect(read).to_have_text("Empty")
    expect(field.get_by_role("textbox")).to_be_hidden()

    field.get_by_role("button", name="Edit PR link").click()
    field.get_by_role("textbox").fill(PR_URL)
    field.get_by_role("button", name="Save").click()
    chip = read.get_by_role("link", name=re.compile(r"^PR #339"))
    expect(chip).to_be_visible()

    page.reload()
    expect(chip).to_be_visible()
    _saves_in_the_timeline(page, "set PR link to")

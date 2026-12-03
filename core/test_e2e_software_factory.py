"""The software factory landing in a real browser (K337): the walk-through
moves its example card with Back, Next step and the dots, the tabs work from
the keyboard, the Design step is approved on the card, and the page never
scrolls sideways (the board's columns scroll inside it)."""

import re

import pytest
from playwright.sync_api import Page, expect

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]


def _no_horizontal_scroll(page: Page) -> None:
    width = page.evaluate(
        "() => ({ page: document.documentElement.scrollWidth, view: window.innerWidth })"
    )
    assert width["page"] <= width["view"], width


def _open(page: Page) -> None:
    page.goto("/software-factory/")
    expect(page.get_by_role("tab", name="A bug from Sentry")).to_be_visible()


@pytest.mark.both_widths
def test_walks_the_bug_card_through_the_board(page: Page) -> None:
    _open(page)
    _no_horizontal_scroll(page)
    bug = page.locator("#story-bug")
    board = bug.get_by_role("group", name="Example board: Symban — Bugs")
    expect(page.get_by_role("tab", name="A bug from Sentry")).to_have_attribute(
        "aria-selected", "true"
    )
    expect(bug.get_by_text("Step 1 of 8", exact=True)).to_be_visible()
    expect(bug.get_by_role("button", name="Back")).to_be_disabled()
    expect(board.locator(".sf-here")).to_contain_text("Intake and triage")
    expect(board).to_contain_text("Opened by the integration")

    bug.get_by_role("button", name="Next step").click()
    expect(bug.get_by_text("Step 2 of 8", exact=True)).to_be_visible()
    expect(bug.get_by_role("heading", name="The Triager sorts it")).to_be_visible()
    expect(board).to_contain_text("Triager working")

    bug.get_by_role("button", name="Step 7: A person deploys").click()
    expect(board.locator(".sf-here")).to_contain_text("Awaiting deploy")
    expect(board).to_contain_text("A person deploys to production")
    expect(bug.get_by_role("status")).to_have_text("Step 7 of 8: A person deploys")

    bug.get_by_role("button", name="Next step").click()
    expect(bug.get_by_role("button", name="Next step")).to_be_disabled()
    bug.get_by_role("button", name="Back").click()
    expect(bug.get_by_text("Step 7 of 8", exact=True)).to_be_visible()
    _no_horizontal_scroll(page)


def test_the_feature_card_waits_on_you_and_you_approve_it(page: Page) -> None:
    _open(page)
    page.get_by_role("tab", name="A bug from Sentry").focus()
    page.keyboard.press("ArrowRight")

    feature_tab = page.get_by_role("tab", name="A new feature")
    expect(feature_tab).to_be_focused()
    expect(feature_tab).to_have_attribute("aria-selected", "true")
    expect(page.locator("#story-bug")).to_be_hidden()
    feature = page.locator("#story-feature")
    feature.get_by_role("button", name="Next step").click()
    feature.get_by_role("button", name="Next step").click()
    expect(feature.get_by_text("Step 3 of 7", exact=True)).to_be_visible()
    expect(feature).to_contain_text("Waiting on you")

    feature.get_by_role("button", name="Approve A").click()

    expect(feature.get_by_role("status")).to_have_text("Approved. Design is working again.")
    expect(feature).to_contain_text("Approved by you")
    expect(feature).to_contain_text(re.compile(r"Design\s+working"))
    expect(feature.get_by_role("button", name="Next step")).to_be_focused()
    _no_horizontal_scroll(page)

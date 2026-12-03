"""The agents chip in a real browser (K336): always in the top bar, it
names when agents last ran and is the board's only way to "Keep it
running"; while nobody attends the board it is amber, and Dismiss turns it
neutral without hiding it. K346 (a card waiting for an agent never turns
it amber) is the server's HTML, proved by apps/boards/test_views.py."""

import re
from collections.abc import Callable
from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Locator, Page, expect

from apps.agents.domain.actors import Actor
from apps.tasks._e2e_helpers import SignedInBoard, a_signed_in_board
from apps.tasks._stalled_helpers import quiet_for
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.usecases import assign_task, set_agent_status

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

CARD = "Call Acme"


def _agent_ran_on_a_card(board: SignedInBoard) -> int:
    """A card the board's agent is on and just reported on."""
    task_id = board.task(CARD)
    person = Actor.person(board.user.id)
    agent = Actor.agent(board.agent_id)
    assign_task.execute(board.workspace_id, task_id, agent, actor=person)
    set_agent_status.execute(agent, task_id, AgentStatus.STOPPED)
    return task_id


def _chip(page: Page, name: str) -> Locator:
    return page.get_by_role("button", name=re.compile(f"^{name}"))


def _background(chip: Locator) -> str:
    return str(chip.evaluate("el => getComputedStyle(el).backgroundColor"))


def test_active_agents_chip_opens_keep_it_running(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    _agent_ran_on_a_card(board)

    page.goto(f"/b/{board.board_id}/")
    chip = _chip(page, "Agents ran just now")
    expect(chip).to_be_visible()
    expect(page.locator("[data-switcher]").get_by_text("Keep it running")).to_have_count(0)

    chip.click()
    popover = page.get_by_role("dialog", name="Agents are running")
    expect(popover).to_be_visible()
    expect(popover.get_by_role("button", name="Dismiss")).to_have_count(0)
    popover.get_by_role("link", name="Keep it running").click()

    expect(page.locator("#keep-running-slot dialog")).to_be_visible()
    expect(popover).to_be_hidden()


def test_dismiss_turns_an_inactive_chip_neutral_and_keeps_it(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = _agent_ran_on_a_card(board)
    quiet_for(task_id, timedelta(hours=7))

    page.goto(f"/b/{board.board_id}/")
    chip = _chip(page, "No update · 7 h")
    expect(chip).to_be_visible()
    amber = _background(chip)

    chip.click()
    page.get_by_role("dialog").get_by_role("button", name="Dismiss").click()

    expect(chip).to_be_visible()
    expect(chip).to_be_focused()
    expect(page.locator("#agents-chip")).to_have_attribute("data-dismissed", "")
    assert _background(chip) != amber

    page.reload()
    expect(page.locator("#agents-chip")).to_have_attribute("data-dismissed", "")
    expect(_chip(page, "No update · 7 h")).to_be_visible()

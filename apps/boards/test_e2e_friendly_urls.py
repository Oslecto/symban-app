"""Friendly URLs in a real browser (K345): opening a card puts the card's
in the address bar, a reload of it shows the card again with its key in the
tab title, and closing it goes back to the board's. The old numeric links'
redirects are the server's, proved by apps/boards/test_friendly_urls.py."""

import re
from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect

from apps.tasks._e2e_helpers import a_signed_in_board

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]


def test_the_board_and_the_card_carry_their_names_in_the_url(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Write the brief")
    board_url = re.compile(rf"/b/{board.board_id}-launch/$")
    card_url = re.compile(rf"/b/{board.board_id}-launch/t/{task_id}-l1-write-the-brief/$")

    page.goto(f"/b/{board.board_id}/")
    expect(page).to_have_url(board_url)

    page.get_by_role("link", name="Write the brief").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("heading", name="Write the brief")).to_be_visible()
    expect(page).to_have_url(card_url)

    page.reload()
    expect(dialog.get_by_role("heading", name="Write the brief")).to_be_visible()
    expect(page).to_have_url(card_url)
    expect(page).to_have_title("L1 — Write the brief · Launch · Symban")

    dialog.get_by_role("link", name="Close").click()
    expect(dialog).to_have_count(0)
    expect(page).to_have_url(board_url)

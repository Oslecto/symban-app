"""An HTML attachment in the viewer over the card (K312), in a real browser:
the page shows inside an <iframe sandbox="">, its script never runs (so it
cannot read the cookie or reach the board), and a link aimed at the top
window leaves the board where it was."""

from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect

from apps.agents.domain.actors import Actor
from apps.tasks._e2e_helpers import a_signed_in_board
from apps.tasks.domain.attachments import UI_MAX_BYTES
from apps.tasks.usecases import add_attachment

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

PAGE = b"""<!DOCTYPE html>
<html><head><script>
document.documentElement.dataset.cookie = document.cookie;
parent.document.title = "PWNED";
</script></head>
<body><h1>Quarterly report</h1><a href="/" target="_top">Leave the board</a></body></html>
"""


def test_html_shows_sandboxed_with_its_script_off(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Write the brief")
    add_attachment.execute(
        board.workspace_id,
        task_id,
        "report.html",
        PAGE,
        limit=UI_MAX_BYTES,
        actor=Actor.person(board.user.id),
    )
    page.goto(f"/t/{task_id}/")
    card = page.locator("#task-modal")
    expect(card.locator("#task-modal-title")).to_be_visible()
    title = page.title()

    card.locator("#attachments").get_by_role("link", name="report.html").click()

    viewer = page.get_by_role("dialog", name="report.html")
    expect(viewer).to_be_visible()
    expect(viewer.get_by_text("Sandboxed: scripts, forms and cookies are off")).to_be_visible()
    framed = page.frame_locator('iframe[title="report.html"]')
    # The script sits before the heading, so it would have run by now.
    expect(framed.get_by_role("heading", name="Quarterly report")).to_be_visible()
    expect(framed.locator("html[data-cookie]")).to_have_count(0)
    assert page.title() == title
    url = page.url

    framed.get_by_role("link", name="Leave the board").click()
    page.wait_for_load_state("networkidle")

    expect(page).to_have_url(url)
    expect(viewer).to_be_visible()

"""The public home in a real browser (K278.3): the example board's Approve
does not move the page (K271). The captions track (K273) and the MCP strip
are the server's HTML, proved by core/test_views.py (K367)."""

import re
from typing import Literal

import pytest
from playwright.sync_api import Page, expect

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

MCP_CLIENTS = ["Claude Code", "Cursor", "Claude.ai", "Grok Bot", "ChatGPT"]

# Records, every frame from the click until stop(), the example board's
# height and the MCP strip's top on the page: a jump that lasts one frame
# (the card leaving, the slot giving way) shows up, not only the end state.
RECORD_LAYOUT = """
() => {
  const board = document.querySelector("[data-board]");
  const strip = document.getElementById("mcp-clients");
  const samples = [];
  let recording = true;
  function sample() {
    samples.push({
      board: board.getBoundingClientRect().height,
      strip: strip.getBoundingClientRect().top + window.scrollY,
    });
    if (recording) requestAnimationFrame(sample);
  }
  sample();
  window.__k271 = { samples, stop: () => { recording = false; sample(); } };
}
"""

LAYOUT = """
() => ({
  board: document.querySelector("[data-board]").getBoundingClientRect().height,
  strip: document.getElementById("mcp-clients").getBoundingClientRect().top + window.scrollY,
})
"""


def _open_home(page: Page) -> None:
    """The home with its web font in: the font swapping in after the first
    measure would move the page with no Approve involved."""
    page.goto("/")
    page.evaluate("document.fonts.ready.then(() => true)")


def _no_horizontal_scroll(page: Page) -> None:
    width = page.evaluate(
        "() => ({ page: document.documentElement.scrollWidth, view: window.innerWidth })"
    )
    assert width["page"] <= width["view"], width


@pytest.mark.parametrize(
    "browser_context_args", [360, 800, 1280], indirect=True, ids=["360px", "800px", "1280px"]
)
@pytest.mark.parametrize("reduced_motion", ["no-preference", "reduce"])
def test_approve_on_the_example_board_does_not_move_the_page(
    page: Page, reduced_motion: Literal["no-preference", "reduce"]
) -> None:
    """K271, with the motion on and with prefers-reduced-motion."""
    page.emulate_media(reduced_motion=reduced_motion)
    _open_home(page)
    _no_horizontal_scroll(page)
    before = page.evaluate(LAYOUT)

    page.evaluate(RECORD_LAYOUT)
    page.get_by_role("button", name="Approve").click()
    expect(page.locator("[data-board-status]")).to_have_text("Approved. The card moved to Done.")
    card = page.locator("[data-done] [data-cards] [data-ask-card]")
    expect(card).to_contain_text("Approved by you")
    expect(page.locator("[data-slot]")).to_have_count(0)
    # The arrival is animated only with motion on; wait for it to end.
    expect(card).to_have_class(
        re.compile(r"\bhb-arrive\b") if reduced_motion == "no-preference" else "hb-card"
    )
    page.wait_for_function(
        "() => document.querySelector('[data-ask-card]').getAnimations().length === 0"
    )
    samples = page.evaluate("() => { window.__k271.stop(); return window.__k271.samples; }")

    # Under a pixel is rounding, not a jump: landing.js pins the columns at
    # their offsetHeight, a whole number, so a 323.11px board ends at 323px.
    worst = max(
        max(abs(s["board"] - before["board"]), abs(s["strip"] - before["strip"])) for s in samples
    )
    assert worst < 1, (before, samples)
    _no_horizontal_scroll(page)

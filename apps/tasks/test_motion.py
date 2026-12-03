"""Live board motion (K159).

The behaviour is in ``tasks/motion.js``. Node runs that file the way the
board will: skip rules, reduced motion, and a move that keeps the card
node. The CSS tokens are pinned here so the curves cannot drift from the
script.
"""

from pathlib import Path

import pytest

from core._node_helpers import run_node_test

MOTION_TEST = Path(__file__).parent / "static" / "tasks" / "motion.test.js"
APP_CSS = Path(__file__).resolve().parents[2] / "core" / "static" / "css" / "app.css"


@pytest.mark.unit
def test_live_motion() -> None:
    run_node_test(MOTION_TEST)


@pytest.mark.unit
def test_motion_easing_matches_the_approved_curves() -> None:
    css = APP_CSS.read_text().replace(" ", "")
    assert "--ease-enter:cubic-bezier(.2,.8,.2,1);" in css
    assert "--ease-exit:cubic-bezier(.4,0,1,1);" in css
    assert "--ease-move:cubic-bezier(.45,0,.2,1);" in css
    assert "--ease-pop:cubic-bezier(.34,1.56,.64,1);" in css
    assert ".board-motion-fly{position:fixed;" in css
    assert ".avatar-signal.motion-hold{animation:none}" in css
    assert "stroke:var(--ok)" in css

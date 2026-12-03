"""The live status rules (K354, K367).

Node runs ``tasks/live_status.test.js``: when "Live updates paused" is due
(a drop of 15 s from its first close, stopped by an open, never for the
server's 4000 close) and that a failing poll takes its place. The page
wiring stays in a browser (apps/boards/test_e2e_live_status.py)."""

from pathlib import Path

import pytest

from core._node_helpers import run_node_test

LIVE_STATUS_TEST = Path(__file__).parent / "static" / "tasks" / "live_status.test.js"


@pytest.mark.unit
def test_live_status_rules() -> None:
    run_node_test(LIVE_STATUS_TEST)

"""The open board's browser notifications (K232.2, K238, K241): Node runs
js/notify.test.js, as tasks/test_motion.py does for the live board."""

from pathlib import Path

import pytest

from core._node_helpers import run_node_test

NOTIFY_TEST = Path(__file__).parent / "static" / "js" / "notify.test.js"


@pytest.mark.unit
def test_notify_script() -> None:
    run_node_test(NOTIFY_TEST)

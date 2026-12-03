"""The agents chip's script (K180): Node runs boards/agents_chip.test.js,
as tasks/test_motion.py does for the live board's motion."""

from pathlib import Path

import pytest

from core._node_helpers import run_node_test

CHIP_TEST = Path(__file__).parent / "static" / "boards" / "agents_chip.test.js"


@pytest.mark.unit
def test_agents_chip_script() -> None:
    run_node_test(CHIP_TEST)

"""The setup banner's script (K320): Node runs boards/setup_banner.test.js,
as test_agents_chip.py does for the agents chip."""

from pathlib import Path

import pytest

from core._node_helpers import run_node_test

BANNER_TEST = Path(__file__).parent / "static" / "boards" / "setup_banner.test.js"


@pytest.mark.unit
def test_setup_banner_script() -> None:
    run_node_test(BANNER_TEST)

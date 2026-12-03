"""Which links in a card's text open the attachment viewer (tasks/viewer.js, K369).

Node runs ``viewer.test.js``: an uploaded image's link maps to its preview
and id, any other link to nothing.
"""

from pathlib import Path

import pytest

from core._node_helpers import run_node_test

VIEWER_TEST = Path(__file__).parent / "static" / "tasks" / "viewer.test.js"


@pytest.mark.unit
def test_viewer_rules() -> None:
    run_node_test(VIEWER_TEST)

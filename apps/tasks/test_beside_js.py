"""The keys of the comment box over the expanded .md (tasks/beside.js, K390).

Node runs ``beside.test.js``: Esc inside the open box minimizes it, C away
from a field opens it again, and nothing changes beside the card.
"""

from pathlib import Path

import pytest

from core._node_helpers import run_node_test

BESIDE_TEST = Path(__file__).parent / "static" / "tasks" / "beside.test.js"


@pytest.mark.unit
def test_beside_composer_keys() -> None:
    run_node_test(BESIDE_TEST)

"""The @ autocomplete's rules (tasks/mentions.js, K115.6, K231, K297).

Node runs ``mentions.test.js``: who the list offers, what it inserts and
where it floats, including inside the part of the page a phone's keyboard
leaves visible (K297).
"""

from pathlib import Path

import pytest

from core._node_helpers import run_node_test

MENTIONS_TEST = Path(__file__).parent / "static" / "tasks" / "mentions.test.js"


@pytest.mark.unit
def test_mentions_rules() -> None:
    run_node_test(MENTIONS_TEST)

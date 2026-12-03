"""The send shortcut's rules (core/static/js/send_keys.js, K362).

Node runs ``send_keys.test.js``: which platform reads "⌘ Enter" and which
keys send. The page wiring is proved by apps/tasks/test_e2e_send_keys.py.
"""

from pathlib import Path

import pytest

from core._node_helpers import run_node_test

SEND_KEYS_TEST = Path(__file__).parent / "static" / "js" / "send_keys.test.js"


@pytest.mark.unit
def test_send_keys_rules() -> None:
    run_node_test(SEND_KEYS_TEST)

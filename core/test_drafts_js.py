"""The draft store's rules (core/static/js/drafts.js, K359.1).

Node runs ``drafts.test.js``: the key per person, card and field, what is
kept, how old a draft reads, the 30-day and 50-draft sweep and what signing
out removes. The page wiring is proved by apps/tasks/test_e2e_drafts.py.
"""

from pathlib import Path

import pytest

from core._node_helpers import run_node_test

DRAFTS_TEST = Path(__file__).parent / "static" / "js" / "drafts.test.js"


@pytest.mark.unit
def test_drafts_rules() -> None:
    run_node_test(DRAFTS_TEST)

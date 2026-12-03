"""The task modal's size choice (core/static/js/modal_size.js, K388).

Node runs ``modal_size.test.js``: what is read from and written to the
browser's storage and the root attribute app.css sizes the dialog from.
The size itself is proved by the PR's screenshots (no e2e: a visual
adjustment, playbook v26).
"""

from pathlib import Path

import pytest
from django.test import Client

from core._node_helpers import run_node_test

MODAL_SIZE_TEST = Path(__file__).parent / "static" / "js" / "modal_size.test.js"


@pytest.mark.unit
def test_modal_size_rules() -> None:
    run_node_test(MODAL_SIZE_TEST)


@pytest.mark.integration
def test_head_sets_the_modal_size_before_the_first_stylesheet(client: Client) -> None:
    """Like the theme (K50): the saved size is on <html> before the first
    paint, so the modal and its skeleton never open at the other size. A
    deferred script would run after the first paint."""
    html = client.get("/login/").content.decode()

    script = html.find('<script src="/static/js/modal_size.js"></script>')
    first_css = html.find('<link rel="stylesheet"')
    assert 0 < script < first_css

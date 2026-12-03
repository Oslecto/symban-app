"""The Node runner behind the JS tests (K250): when `node` does not resolve,
the test fails with how to fix it, not with nodenv's exit 127."""

import stat
from pathlib import Path

import pytest

from core._node_helpers import run_node_test

MISSING = "Node 22 not found: run `nodenv install 22.22.0`"


@pytest.mark.unit
def test_fails_with_the_fix_when_node_is_not_on_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    with pytest.raises(pytest.fail.Exception, match=MISSING):
        run_node_test(tmp_path / "x.test.js")


@pytest.mark.unit
def test_fails_with_the_fix_when_the_node_shim_has_no_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What the nodenv shim does in a checkout with no .node-version.
    shim = tmp_path / "node"
    shim.write_text("#!/bin/sh\necho 'nodenv: node: command not found' >&2\nexit 127\n")
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", str(tmp_path))

    with pytest.raises(pytest.fail.Exception, match=MISSING):
        run_node_test(tmp_path / "x.test.js")


@pytest.mark.unit
def test_reports_the_node_output_when_a_js_test_fails(tmp_path: Path) -> None:
    failing = tmp_path / "failing.test.js"
    failing.write_text(
        "const test = require('node:test');\n"
        "test('boom', () => { throw new Error('js assertion broke'); });\n"
    )

    with pytest.raises(AssertionError, match="js assertion broke"):
        run_node_test(failing)

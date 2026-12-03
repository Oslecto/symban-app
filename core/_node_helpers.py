"""Runs a `node --test` file from a pytest test (K250).

The Node version is pinned in `.node-version` at the repo root, which nodenv
reads in any checkout. When `node` still does not resolve (nodenv without
that version, or no Node at all), the test fails with how to fix it instead
of the shim's bare exit 127.
"""

import subprocess
from pathlib import Path

import pytest

NODE_MISSING = (
    "Node 22 not found: run `nodenv install 22.22.0` (the version is pinned in .node-version)."
)


def _require_node() -> None:
    try:
        version = subprocess.run(["node", "--version"], check=False, capture_output=True, text=True)
    except FileNotFoundError:
        pytest.fail(NODE_MISSING)
    if version.returncode != 0:
        pytest.fail(f"{NODE_MISSING}\n{version.stderr}")


def run_node_test(test_file: Path) -> None:
    _require_node()
    result = subprocess.run(
        ["node", "--test", str(test_file)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr

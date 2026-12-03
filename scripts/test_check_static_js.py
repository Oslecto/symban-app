"""Tests for the pre-commit check that keeps static scripts out of the global scope (K372)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from scripts import check_static_js as hook

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = Path(__file__).with_name("check_static_js.py")

IIFE = '(function () {\n  "use strict";\n  function focusables() {}\n})();\n'


def _line(source: str) -> int | None:
    problem = hook.find_problem(source)
    return problem[0] if problem else None


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(IIFE, id="iife"),
        pytest.param('(() => {\n  "use strict";\n  const a = 1;\n})();\n', id="arrow-iife"),
        pytest.param(
            "(function (root) {\n  'use strict';\n  root.X = 1;\n})(window);\n", id="args"
        ),
        pytest.param(
            "// Header comment.\n/* block */\n" + IIFE + "// trailing\n",
            id="comments-around",
        ),
        pytest.param('"use strict";\n(function () {\n  const a = 1;\n})();\n', id="file-directive"),
        pytest.param(
            "(function (root, factory) {\n"
            "  const api = factory();\n"
            '  if (typeof module === "object" && module.exports) module.exports = api;\n'
            "  root.Choices = api;\n"
            '})(typeof globalThis !== "undefined" ? globalThis : this, function () {\n'
            '  "use strict";\n'
            "  return {};\n"
            "});\n",
            id="umd",
        ),
        pytest.param(
            '(function () {\n  "use strict";\n'
            '  const s = "})(); function x() {}";\n'
            "  const t = `a ${ { b: '}' }.b } })();`;\n"
            "  const r = /[)}]\\/(/g;\n"
            "  const d = 4 / 2 / 1;\n"
            "})();\n",
            id="strings-templates-regex",
        ),
        pytest.param('import { a } from "./a.js";\nexport function b() {}\n', id="es-module"),
    ],
)
def test_accepts_scoped_strict_scripts(source: str) -> None:
    assert hook.find_problem(source) is None


@pytest.mark.parametrize(
    ("source", "line"),
    [
        pytest.param("function focusables() {}\n", 1, id="top-level-function"),
        pytest.param("{\n  function focusables() {}\n}\n", 1, id="loose-block-k360-1"),
        pytest.param("const a = 1;\n", 1, id="top-level-const"),
        pytest.param(IIFE + "function focusables() {}\n", 5, id="function-after-iife"),
        pytest.param("function focusables() {}\n" + IIFE, 1, id="function-before-iife"),
        pytest.param("(function () {\n  const a = 1;\n})();\n", 1, id="iife-not-strict"),
        pytest.param(
            '(function (root, factory) {\n  "use strict";\n  root.X = factory();\n'
            "})(this, function () {\n  return {};\n});\n",
            1,
            id="umd-factory-not-strict",
        ),
        pytest.param("(window.X);\n", 1, id="parens-not-a-function"),
        pytest.param('(function () {\n  "use strict";\n})\n', 1, id="never-called"),
        pytest.param("", 1, id="empty"),
    ],
)
def test_refuses_code_in_the_global_scope(source: str, line: int) -> None:
    assert _line(source) == line


def test_refuses_the_original_k360_1_error() -> None:
    """modal.js and labels.js as they were at 5456ab85, before #422 renamed the clash."""
    modal = (ROOT / "apps/tasks/static/tasks/modal.js").read_text(encoding="utf-8")
    original = "function focusables(dialog) {\n  return [...dialog.querySelectorAll('a')];\n}\n"

    assert hook.find_problem(modal) is None
    assert _line(original + modal) == 1
    assert _line(modal + original) == len(modal.splitlines()) + 1


def test_every_static_script_in_the_repo_passes() -> None:
    paths = sorted(
        str(path)
        for pattern in ("apps/*/static/**/*.js", "core/static/**/*.js")
        for path in ROOT.glob(pattern)
        if not path.name.endswith(".test.js")
    )

    assert len(paths) > 40
    assert hook.main(paths) == 0


def test_cli_exits_non_zero_and_says_how_to_fix(tmp_path: Path) -> None:
    bad = tmp_path / "labels.js"
    bad.write_text("{\n  function focusables() {}\n}\n", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(bad)], capture_output=True, text=True, check=False
    )

    assert result.returncode == 1
    assert f"{bad}:1:" in result.stderr
    assert '"use strict"' in result.stderr
    assert "window." in result.stderr


def test_cli_exits_zero_for_a_scoped_script(tmp_path: Path) -> None:
    good = tmp_path / "ok.js"
    good.write_text(IIFE, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(good)], capture_output=True, text=True, check=False
    )

    assert (result.returncode, result.stderr) == (0, "")


def test_skips_vendored_files_but_not_the_apps_own(tmp_path: Path) -> None:
    # K90.1: static/vendor holds byte-for-byte third-party copies (htmx
    # declares `var htmx` on purpose); their sha256 is pinned instead
    # (core/test_vendored_assets.py).
    global_var = "var htmx = function () {}();\n"
    vendored = tmp_path / "core" / "static" / "vendor" / "htmx" / "htmx.min.js"
    own = tmp_path / "core" / "static" / "js" / "htmx.min.js"
    for path in (vendored, own):
        path.parent.mkdir(parents=True)
        path.write_text(global_var, encoding="utf-8")

    assert hook.main([str(vendored)]) == 0
    assert hook.main([str(own)]) == 1

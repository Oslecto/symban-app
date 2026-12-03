"""Tests for the pre-commit check against Unicode-digit parsing (K192)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from scripts import check_isdigit as hook

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).with_name("check_isdigit.py")


def _offenders(source: str) -> list[int]:
    return [line for line, _ in hook.find_offenders(source)]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("ok = raw.isdigit()\n", id="call"),
        pytest.param("if raw.isdigit() and int(raw) > 0:\n    pass\n", id="the-k192-pattern"),
        pytest.param("ok = raw.isdecimal()\n", id="isdecimal"),
        pytest.param("ok = raw.isnumeric()\n", id="isnumeric"),
        pytest.param("ok = list(map(str.isdigit, values))\n", id="method-reference"),
        pytest.param("ok = raw.isascii() or raw.isdigit()\n", id="or-is-no-guard"),
        pytest.param("ok = other.isascii() and raw.isdigit()\n", id="guard-on-another-value"),
        pytest.param("ok = raw.isdigit() and raw.isascii()\n", id="guard-after-the-check"),
    ],
)
def test_flags_unicode_digit_checks(source: str) -> None:
    assert _offenders(source) == [1]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("ok = raw.isascii() and raw.isdigit()\n", id="ascii-guard"),
        pytest.param(
            "ok = not (raw.isascii() and raw.isdigit()) or len(raw) > 3\n", id="negated-guard"
        ),
        pytest.param(
            "ok = req.META['X'].isascii() and req.META['X'].isdigit()\n", id="guard-on-expression"
        ),
        pytest.param("ok = raw.isalpha()\n", id="other-str-methods"),
        pytest.param("isdigit = 1\n", id="a-name-not-an-attribute"),
    ],
)
def test_allows_ascii_guarded_checks_and_other_code(source: str) -> None:
    assert _offenders(source) == []


def test_reports_each_offending_line() -> None:
    source = "a = x.isdigit()\nb = 1\nc = y.isascii() and y.isdigit()\nd = z.isdigit()\n"
    assert _offenders(source) == [1, 4]


def test_main_fails_with_a_message_that_points_to_the_helper(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "views.py"
    bad.write_text("x = 1\nok = raw.isdigit() and int(raw)\n")
    good = tmp_path / "good.py"
    good.write_text("ok = raw.isascii() and raw.isdigit()\n")

    assert hook.main([str(good), str(bad)]) == 1

    err = capsys.readouterr().err
    assert f"{bad}:2:" in err
    assert "core.ids.parse_positive_id" in err
    assert "isascii() and" in err
    assert str(good) not in err


def test_main_passes_clean_files(tmp_path: Path) -> None:
    good = tmp_path / "good.py"
    good.write_text("from core.ids import parse_positive_id\nok = parse_positive_id(raw)\n")

    assert hook.main([str(good)]) == 0


def test_runs_as_the_pre_commit_entry(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text("ok = raw.isdigit()\n")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(bad)], capture_output=True, text=True, check=False
    )

    assert result.returncode == 1
    assert "parse_positive_id" in result.stderr


def test_apps_and_core_are_clean() -> None:
    root = SCRIPT.parent.parent
    files = sorted(str(p) for d in ("apps", "core") for p in (root / d).rglob("*.py"))

    assert hook.main(files) == 0

"""Tests for the pre-commit check against regexes that backtrack for seconds (K441)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import check_redos as hook

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).with_name("check_redos.py")

# K437's quadratic regex (PR #501 at b827ee05): 2.7 s on a 20k-character invite.
K437_NAMED = r'(?<![^,;\s])(?:"[^"]*"|[^<>,;@"\s][^<>,;@"\n]*)?\s*<([^<>]*)>'
# Its fix, a single pass where each alternative stops at the next quote or "<".
K437_PIECES = (
    r'(?P<quoted>"[^"]*")|(?P<angle><[^<>]*>)|(?P<separator>[,;\n\r])'
    r"|[^\S\n\r]+|(?P<word>[^\s,;]+)"
)


def _kinds(pattern: str, *, searched: bool = True, flags: int = 0) -> list[str]:
    return [p.split(":")[0] for p in hook.find_problems(pattern, flags, searched)]


@pytest.mark.parametrize(
    ("pattern", "searched", "kinds"),
    [
        pytest.param(K437_NAMED, True, ["overlap", "rescan"], id="k437-named"),
        pytest.param(r"(a+)+$", False, ["nested"], id="classic-nested"),
        pytest.param(r"(\w+\s?)*$", False, ["nested"], id="words-and-optional-space"),
        pytest.param(r"^\s*\w*\s*x", False, ["overlap"], id="optional-piece-between"),
        pytest.param(r"^(?:ab|\wc)+$", False, ["nested"], id="alike-alternatives"),
        pytest.param(r"[^@\s]+@[^@\s]+\.[^@\s]+", True, ["rescan"], id="searched-email"),
        pytest.param(r"[A-Za-z0-9._%+-]+@in\.example\b", True, ["rescan"], id="k441-inbound"),
        pytest.param(r"\s*\(.*\)\s*$", True, ["rescan"], id="lazy-scan-for-a-closer"),
        pytest.param(r"^(a|aa)+$", False, ["nested"], id="factored-prefix-alternation"),
        pytest.param(r"^(ab|abab)+$", False, ["nested"], id="repeat-of-another-alternative"),
        pytest.param(r"^(aa?)+$", False, ["nested"], id="optional-end-starts-an-iteration"),
        pytest.param(
            r"(?:(?<![a-z.-])|(?<=com))[a-z.-]+@x\.com\b", True, ["rescan"], id="guard-inside-run"
        ),
        pytest.param(r"(?<![a-z])[a-z.-]+@x\.com", True, ["rescan"], id="guard-misses-run-chars"),
    ],
)
def test_flags_backtracking_shapes(pattern: str, searched: bool, kinds: list[str]) -> None:
    assert _kinds(pattern, searched=searched) == kinds


@pytest.mark.parametrize(
    "pattern",
    [
        pytest.param(K437_PIECES, id="k437-fix"),
        pytest.param(r"<([^<>\s]+)>", id="run-cannot-hold-a-start"),
        pytest.param(r"^(?:\s*(?:re|fwd?|enc|res)\s*:)+\s*", id="iterations-end-at-a-delimiter"),
        pytest.param(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@in\.example\b", id="run-start"),
        pytest.param(r"^\s*+\w*\s*+x", id="possessive"),
        pytest.param(r"\s+", id="nothing-after-the-run-can-fail"),
        pytest.param(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", id="bounded"),
        pytest.param(r"(?:\.[a-z0-9]+)*", id="iterations-start-at-a-delimiter"),
        pytest.param(r"^(a|ab)+$", id="alternatives-that-cannot-split"),
        pytest.param(
            r"(?:(?<![a-z.-])|(?<=@x\.com))[a-z.-]+@x\.com\b", id="run-start-or-after-a-match"
        ),
    ],
)
def test_passes_linear_shapes(pattern: str) -> None:
    assert hook.find_problems(pattern, 0, True) == []


def test_matched_patterns_are_not_rescanned() -> None:
    assert _kinds(r"[^@\s]+@[^@\s]+\.[^@\s]+", searched=False) == []


def test_ignorecase_widens_the_character_sets() -> None:
    pattern = r"^[a-z]*[A-Z]*x"

    assert _kinds(pattern, searched=False) == []
    assert _kinds(pattern, searched=False, flags=re.IGNORECASE) == ["overlap"]


def test_a_case_variant_longer_than_one_character_is_skipped() -> None:
    # "ß".upper() is "SS".
    assert hook.find_problems(r"^[a-zß]+x", re.IGNORECASE, True) == []


def _lines(source: str) -> list[int]:
    return [line for line, _ in hook.find_offenders(source)]


def test_reads_compile_and_module_functions() -> None:
    source = (
        "import re\n"
        "A = re.compile(r'(a+)+$')\n"
        "b = re.sub(r'\\s*\\w*\\s*x', '', text)\n"
        "c = re.fullmatch(r'[^@]+@[^@]+', text)\n"
    )

    assert _lines(source) == [2, 3, 3]  # the searched sub() also rescans


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("import re as r\nP = r.compile(r'(a+)+$')\n", id="module-alias"),
        pytest.param("from re import compile\nP = compile(r'(a+)+$')\n", id="imported-function"),
        pytest.param("from re import sub as s\nt = s(r'(a+)+$', '', x)\n", id="function-alias"),
    ],
)
def test_reads_calls_through_import_aliases(source: str) -> None:
    assert _lines(source) == [2]


def test_resolves_module_constants_and_f_strings() -> None:
    source = (
        "import re\n"
        "_RUN = r'[^<>,;@\"\\n]*'\n"
        "NAMED = re.compile(rf'(?:[^<>,;@\"\\s]{_RUN})?\\s*<([^<>]*)>')\n"
    )

    assert _lines(source) == [3, 3]


def test_a_compiled_pattern_used_only_with_fullmatch_is_not_rescanned() -> None:
    source = "import re\nEMAIL = re.compile(r'[^@\\s]+@[^@\\s]+')\nok = EMAIL.fullmatch(raw)\n"

    assert _lines(source) == []
    assert _lines(source + "found = EMAIL.search(raw)\n") == [2]


def test_reads_the_flags_argument() -> None:
    source = "import re\nP = re.compile(r'^[a-z]*[A-Z]*x', re.IGNORECASE | re.ASCII)\n"

    assert _lines(source) == [2]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "P = re.compile(r'(a+)+$')  # redos: allow input is 8 chars\n", id="same-line"
        ),
        pytest.param(
            "# redos: allow input is 8 chars\nP = re.compile(r'(a+)+$')\n", id="line-above"
        ),
    ],
)
def test_an_allow_marker_with_a_reason_silences_it(source: str) -> None:
    assert _lines("import re\n" + source) == []


def test_an_allow_marker_needs_a_reason() -> None:
    assert _lines("import re\nP = re.compile(r'(a+)+$')  # redos: allow\n") == [2]


def test_skips_patterns_it_cannot_resolve() -> None:
    assert _lines("import re\ndef f(x):\n    return re.compile(x + '(a+)+$')\n") == []


def test_main_fails_and_explains_the_fix(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text(f"import re\nNAMED = re.compile(r'{K437_NAMED}')\n", encoding="utf-8")
    good = tmp_path / "good.py"
    good.write_text(f"import re\nPIECES = re.compile(r'''{K437_PIECES}''')\n", encoding="utf-8")

    failed = subprocess.run(
        [sys.executable, SCRIPT, bad, good], capture_output=True, text=True, check=False
    )
    passed = subprocess.run(
        [sys.executable, SCRIPT, good], capture_output=True, text=True, check=False
    )

    assert failed.returncode == 1
    assert f"{bad}:2: regex can backtrack for seconds (ReDoS, K441): overlap" in failed.stderr
    assert "# redos: allow <reason>" in failed.stderr
    assert str(good) not in failed.stderr
    assert (passed.returncode, passed.stderr) == (0, "")

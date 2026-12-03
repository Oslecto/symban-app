"""Fail when Python code in apps/ or core/ checks digits with `.isdigit()` (K192).

`str.isdigit()` is True for any Unicode digit: "²".isdigit() and
"٣".isdigit() are True, and `int("²")` raises ValueError. So the common
`raw.isdigit() and int(raw)` turned a crafted query string into a 500 and a
webhook delivery into a job that never applied. `.isdecimal()` and
`.isnumeric()` have the same hole ("½".isnumeric() is True), so they are
refused too.

Allowed: the same value checked with `.isascii()` first, in one `and`
(`raw.isascii() and raw.isdigit()`), for what is not a positive id.

    uv run python scripts/check_isdigit.py <file.py> ...
"""

from __future__ import annotations

import ast
import sys

UNICODE_DIGIT_CHECKS = frozenset({"isdigit", "isdecimal", "isnumeric"})

FIX = (
    "accepts Unicode digits ('²', '٣'), and int('²') raises ValueError: "
    "a 500 in a view, a job that never applies (K192).\n"
    "  Fix: parse ids with `core.ids.parse_positive_id(raw)`, None when raw is "
    "not 1-18 ASCII digits above 0.\n"
    "  Not an id (a byte count, a list index, zero allowed)? Check the same value "
    "with `raw.isascii() and raw.isdigit()` and say why in a comment."
)


def _is_ascii_guard(node: ast.expr, receiver: str) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "isascii"
        and ast.dump(node.func.value) == receiver
    )


def _guarded(tree: ast.AST) -> set[int]:
    """The checks of `x.isascii() and ... x.isdigit()`, by node id."""
    guarded: set[int] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And)):
            continue
        for index, value in enumerate(node.values):
            if not (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)):
                continue
            receiver = ast.dump(value.func.value)
            if any(_is_ascii_guard(before, receiver) for before in node.values[:index]):
                guarded.add(id(value.func))
    return guarded


def find_offenders(source: str) -> list[tuple[int, str]]:
    """(line, method) for each digit check that is not ASCII-guarded."""
    tree = ast.parse(source)
    guarded = _guarded(tree)
    return [
        (node.lineno, node.attr)
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and node.attr in UNICODE_DIGIT_CHECKS
        and id(node) not in guarded
    ]


def main(paths: list[str]) -> int:
    rc = 0
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            source = fh.read()
        for line, method in sorted(find_offenders(source)):
            print(f"{path}:{line}: `.{method}()` {FIX}", file=sys.stderr)
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

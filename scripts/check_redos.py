"""Fail when a regex in apps/ or core/ can backtrack in polynomial or exponential time (K441).

K437: `_NAMED` in apps/workspaces/domain/invitations.py was quadratic. A 20k-
character invite text cost 2.7 s of CPU per request, and any signed-in user
could send one. Python's `re` backtracks, so the cost of a pattern is in its
shape, not in the input it was tested with.

The check parses each literal pattern (`re.compile`, `re.search`, `re.sub`...,
also through `import re as r` and `from re import compile`; module-level
string constants and f-strings of them are resolved) with `re._parser` and
flags three shapes:

- overlap: two unbounded repeats with only optional pieces between them,
  where the first can end with a character the second can start with
  (`\\s*\\w*\\s*`, `[^<>]*\\s*<`). Each split of a run between them is tried.
- nested: an unbounded repeat whose body can end with a character its next
  iteration can start with through a variable repeat (`(a+)+`, `(\\w+\\s?)*`),
  whose alternatives can start with the same character (`(ab|\\wc)+`), or
  whose optional end can start the next iteration (`(a|aa)+`, `(aa?)+`).
- rescan: a pattern that is searched (not `match`/`fullmatch`, not anchored
  with `^` or `\\A`) where an unbounded repeat can consume characters the
  match can start with and something mandatory comes after it
  (`[^@\\s]+@`): every start inside a long run scans the rest of it again.
  A leading lookbehind that bounds the starts inside a run clears it
  (`_guards_run`).

It is a heuristic: a shape it flags can still be safe in context. Then say
why on the call's line or the line above: `# redos: allow <reason>`.

    uv run python scripts/check_redos.py <file.py> ...
"""

from __future__ import annotations

import ast
import importlib
import re
import sys
from collections.abc import Iterator
from typing import Any

# re._parser and re._constants are private, so typeshed has no stubs for
# them; importing them by name gives mypy a plain module.
sre = importlib.import_module("re._parser")
c = importlib.import_module("re._constants")
# A parsed node is (opcode, argument), and the argument's shape depends on
# the opcode: Any.
Node = tuple[Any, Any]

# Above this many repetitions a repeat counts as unbounded: past it, a
# quadratic shape on a form-sized input costs seconds, not microseconds.
UNBOUNDED = 100
# The characters a piece is tested against: ASCII and Latin-1, plus a few
# that \s, \w and \d match outside them.
ALPHABET = frozenset(
    [chr(i) for i in range(256)]
    + [chr(n) for n in (0x2014, 0x2028, 0x3000, 0x0663, 0x4E00, 0x212A)]
)
MATCHING = frozenset({"compile", "search", "match", "fullmatch", "sub", "subn", "split", "findall", "finditer"})  # fmt: skip
ANCHORED_METHODS = frozenset({"match", "fullmatch"})
ALLOW = re.compile(r"#\s*redos:\s*allow\s+\S")

FIX = (
    "  Fix: make the pieces disjoint (`[^<>\\s]*` next to `\\s*`), make the repeat possessive "
    "(`*+`) or atomic (`(?>...)`), anchor or bound it (`{0,64}`), or parse without a regex.\n"
    "  Safe in context? Say why: `# redos: allow <reason>` on the call's line or the line above."
)

REPEATS = (c.MAX_REPEAT, c.MIN_REPEAT, c.POSSESSIVE_REPEAT)
BACKTRACKING = (c.MAX_REPEAT, c.MIN_REPEAT)
ZERO_WIDTH = (c.AT, c.ASSERT, c.ASSERT_NOT)
CHAR_OPS = (c.LITERAL, c.NOT_LITERAL, c.ANY, c.IN)

_CATEGORIES = {
    c.CATEGORY_DIGIT: str.isdecimal,
    c.CATEGORY_SPACE: str.isspace,
    c.CATEGORY_WORD: lambda ch: ch.isalnum() or ch == "_",
}
_NEGATED = {
    c.CATEGORY_NOT_DIGIT: c.CATEGORY_DIGIT,
    c.CATEGORY_NOT_SPACE: c.CATEGORY_SPACE,
    c.CATEGORY_NOT_WORD: c.CATEGORY_WORD,
}


class Pattern:
    """One parsed pattern and the character sets of its pieces."""

    def __init__(self, source: str | bytes, flags: int) -> None:
        self.tree = sre.parse(source, flags)
        self.flags = self.tree.state.flags

    # -- characters ---------------------------------------------------------

    def _variants(self, ch: str) -> set[str]:
        if self.flags & re.IGNORECASE:
            # "ß".upper() is "SS": only one-character case variants match one character.
            return {v for v in (ch, ch.lower(), ch.upper()) if len(v) == 1}
        return {ch}

    def _category(self, code: object, ch: str) -> bool:
        if code in _NEGATED:
            return not self._category(_NEGATED[code], ch)
        if self.flags & re.ASCII and not ch.isascii():
            return False
        return _CATEGORIES[code](ch)

    def _in_class(self, items: list[Node], ch: str) -> bool:
        negate = any(op is c.NEGATE for op, _ in items)
        hit = False
        for op, av in items:
            if op is c.LITERAL:
                hit = hit or ch == chr(av)
            elif op is c.RANGE:
                hit = hit or av[0] <= ord(ch) <= av[1]
            elif op is c.CATEGORY:
                hit = hit or self._category(av, ch)
        return hit != negate

    def _matches(self, op: Any, av: Any, ch: str) -> bool:
        if op is c.ANY:
            return bool(self.flags & re.DOTALL) or ch != "\n"
        if op is c.LITERAL:
            return chr(av) in self._variants(ch)
        if op is c.NOT_LITERAL:
            return chr(av) not in self._variants(ch)
        return any(self._in_class(av, v) for v in self._variants(ch))

    def chars(self, node: Node) -> frozenset[str]:
        """Every character `node` can consume."""
        op, av = node
        if op in (c.LITERAL, c.NOT_LITERAL, c.ANY, c.IN):
            return frozenset(ch for ch in ALPHABET if self._matches(op, av, ch))
        return frozenset().union(*(self.chars(n) for n in children(node)))

    # -- structure ----------------------------------------------------------

    def nullable(self, node: Node) -> bool:
        op, av = node
        if op in ZERO_WIDTH or op is c.GROUPREF:
            return True
        if op in REPEATS:
            return av[0] == 0 or all_nullable(self, av[2])
        if op is c.BRANCH:
            return any(all_nullable(self, b) for b in av[1])
        if op in (c.SUBPATTERN, c.ATOMIC_GROUP):
            return all_nullable(self, body(node))
        return False

    def edge(self, seq: list[Node], last: bool) -> frozenset[str]:
        """The characters a match of `seq` can start with (or end with)."""
        found: frozenset[str] = frozenset()
        for node in reversed(seq) if last else seq:
            found |= self.node_edge(node, last)
            if not self.nullable(node):
                break
        return found

    def node_edge(self, node: Node, last: bool) -> frozenset[str]:
        op, av = node
        if op in (c.LITERAL, c.NOT_LITERAL, c.ANY, c.IN):
            return self.chars(node)
        if op is c.BRANCH:
            return frozenset().union(*(self.edge(b, last) for b in av[1]))
        if op in REPEATS or op in (c.SUBPATTERN, c.ATOMIC_GROUP):
            return self.edge(body(node), last)
        if op is c.GROUPREF:
            return ALPHABET
        return frozenset()

    def repeats_at(self, seq: list[Node], last: bool, variable: bool) -> list[Node]:
        """The backtracking repeats a match of `seq` can start (or end) with."""
        found: list[Node] = []
        for node in reversed(seq) if last else seq:
            found += self.node_repeats_at(node, last, variable)
            if not self.nullable(node):
                break
        return found

    def node_repeats_at(self, node: Node, last: bool, variable: bool) -> list[Node]:
        op, av = node
        if op in BACKTRACKING and (av[1] > UNBOUNDED or (variable and av[1] > max(av[0], 1))):
            return [node]
        if op is c.BRANCH:
            return [r for b in av[1] for r in self.repeats_at(b, last, variable)]
        if op in BACKTRACKING or op is c.SUBPATTERN:
            return self.repeats_at(body(node), last, variable)
        return []


def body(node: Node) -> list[Node]:
    op, av = node
    if op in REPEATS:
        return av[2]
    if op is c.SUBPATTERN:
        return av[3]
    if op is c.ATOMIC_GROUP:
        return av
    return []


def children(node: Node) -> list[Node]:
    op, av = node
    if op is c.BRANCH:
        return [n for b in av[1] for n in b]
    if op is c.GROUPREF_EXISTS:
        return [n for b in av[1:] if b is not None for n in b]
    if op in (c.ASSERT, c.ASSERT_NOT):
        return []
    return list(body(node))


def all_nullable(pattern: Pattern, seq: list[Node]) -> bool:
    return all(pattern.nullable(n) for n in seq)


def sequences(seq: list[Node]) -> Iterator[list[Node]]:
    """`seq` and every sequence nested in it, lookarounds included."""
    yield seq
    for op, av in seq:
        if op is c.BRANCH:
            nested = list(av[1])
        elif op is c.GROUPREF_EXISTS:
            nested = [b for b in av[1:] if b is not None]
        elif op in (c.ASSERT, c.ASSERT_NOT):
            nested = [av[1]]
        else:
            nested = [body((op, av))] if body((op, av)) else []
        for inner in nested:
            yield from sequences(inner)


def _overlap(pattern: Pattern, seq: list[Node]) -> list[str]:
    found = []
    for i, left in enumerate(seq):
        for j in range(i + 1, len(seq)):
            for r1 in pattern.node_repeats_at(left, last=True, variable=False):
                for r2 in pattern.node_repeats_at(seq[j], last=False, variable=False):
                    if pattern.node_edge(r1, True) & pattern.node_edge(r2, False):
                        found.append("overlap: two unbounded repeats can trade the same characters")
            if not pattern.nullable(seq[j]):
                break
    return found


def _nested(pattern: Pattern, seq: list[Node]) -> list[str]:
    found = []
    for node in seq:
        op, av = node
        if op not in BACKTRACKING or av[1] <= UNBOUNDED:
            continue
        inner = body(node)
        ends = pattern.repeats_at(inner, last=True, variable=True)
        starts = pattern.repeats_at(inner, last=False, variable=True)
        if any(
            pattern.node_edge(a, True) & pattern.node_edge(b, False) for a in ends for b in starts
        ):
            found.append("nested: a repeat inside a repeat can split a run in many ways")
        # A delimiter that ends every iteration and starts none (`(?:re|res)\s*:`)
        # keeps alike alternatives from cascading across iterations.
        delimited = not pattern.edge(inner, last=True) & pattern.edge(inner, last=False)
        for alternatives in [] if delimited else _branches(inner):
            edges = [pattern.edge(b, last=False) for b in alternatives]
            if any(a & b for k, a in enumerate(edges) for b in edges[k + 1 :]):
                found.append("nested: a repeated alternation whose alternatives start alike")
        if _optional_end_restarts(pattern, inner):
            found.append("nested: an iteration's optional end can be the next iteration")
    return found


def _optional_end_restarts(pattern: Pattern, inner: list[Node]) -> bool:
    """`(a|aa)+`: the parser factors it into `(a(?:|a))+`, so "aa" is one
    iteration or two. True when what may follow an iteration's last required
    piece can start an iteration too."""
    while len(inner) == 1 and inner[0][0] is c.SUBPATTERN:
        inner = inner[0][1][3]
    required = [i for i, n in enumerate(inner) if not pattern.nullable(n)]
    if not required:
        return False
    tail = inner[required[-1] + 1 :]
    return bool(pattern.edge(tail, last=False) & pattern.edge(inner, last=False))


def _branches(seq: list[Node]) -> Iterator[list[list[Node]]]:
    """The alternations at the top of `seq`, through plain groups."""
    for op, av in seq:
        if op is c.BRANCH:
            yield av[1]
        elif op is c.SUBPATTERN:
            yield from _branches(av[3])


def _rescan(
    pattern: Pattern,
    seq: list[Node],
    follow_nullable: bool,
    start: frozenset[str],
    prefix_nullable: bool,
    guard: Node | None = None,
) -> list[str]:
    """`start`: the characters a match reaching `seq` began with;
    `prefix_nullable`: nothing before `seq` had to match a character;
    `guard`: the pattern's leading lookbehind, if any (see `_guards_run`)."""
    found = []
    for i, node in enumerate(seq):
        op, av = node
        follows = follow_nullable and all_nullable(pattern, seq[i + 1 :])
        began = start | (pattern.edge(seq[:i], last=False) if prefix_nullable else frozenset())
        empty = prefix_nullable and all_nullable(pattern, seq[:i])
        path = began | (pattern.node_edge(node, last=False) if empty else frozenset())
        run = pattern.chars(node)
        rescans = op in REPEATS and av[1] > UNBOUNDED and not follows and run & path
        if rescans and not (guard and _guards_run(pattern, guard, run)):
            found.append(
                "rescan: a searched pattern scans a run again from each start in it; "
                "anchor it, use match/fullmatch or start only at a run's start "
                "(`(?<![chars of the run])`)"
            )
        nested = av[1] if op is c.BRANCH else [body(node)]
        for inner in nested:
            found += _rescan(pattern, inner, follows, began, empty, guard)
    return found


def _guards_run(pattern: Pattern, guard: Node, run: frozenset[str]) -> bool:
    """Whether a leading lookbehind lets a match start only a bounded number
    of times inside a run of `run` characters:

    - `(?<![...])` refusing every run character: only at the run's start;
    - `(?<=...)` holding a character outside the run, as in `(?<=@x[.]com)`:
      only within its own length of the run's start;
    - an alternation of these (`(?:(?<![a-z])|(?<=@x[.]com))`): each branch
      bounded, so the whole is."""
    op, av = guard
    if op is c.ASSERT_NOT and av[0] == -1 and len(av[1]) == 1 and av[1][0][0] in CHAR_OPS:
        return run <= pattern.chars(av[1][0])
    if op is c.ASSERT and av[0] == -1:
        return any(n[0] in CHAR_OPS and not pattern.chars(n) & run for n in av[1])
    if op is c.BRANCH:
        return all(len(b) == 1 and _guards_run(pattern, b[0], run) for b in av[1])
    if op is c.SUBPATTERN and len(av[3]) == 1:
        return _guards_run(pattern, av[3][0], run)
    return False


def find_problems(source: str | bytes, flags: int, searched: bool) -> list[str]:
    """What makes the pattern backtrack, one line each (empty when safe)."""
    pattern = Pattern(source, flags)
    seq = list(pattern.tree)
    problems = []
    for inner in sequences(seq):
        problems += _overlap(pattern, inner) + _nested(pattern, inner)
    anchored = (
        bool(seq) and seq[0][0] is c.AT and seq[0][1] in (c.AT_BEGINNING, c.AT_BEGINNING_STRING)
    )
    if searched and not anchored:
        problems += _rescan(pattern, seq, True, frozenset(), True, seq[0] if seq else None)
    return list(dict.fromkeys(problems))


# -- reading the source -------------------------------------------------------


def _constants(tree: ast.Module) -> dict[str, object]:
    """Module-level `NAME = <str, bytes or int literal or f-string of them>`."""
    found: dict[str, object] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target, value = stmt.targets[0], stmt.value
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            target, value = stmt.target, stmt.value
        else:
            continue
        if isinstance(target, ast.Name):
            resolved = _literal(value, found)
            if resolved is not None:
                found[target.id] = resolved
    return found


def _literal(node: ast.expr, names: dict[str, object]) -> object:
    if isinstance(node, ast.Constant) and isinstance(node.value, str | bytes | int):
        return node.value
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            inner = value.value if isinstance(value, ast.FormattedValue) else value
            if isinstance(value, ast.FormattedValue) and (
                value.format_spec or value.conversion != -1
            ):
                return None
            part = _literal(inner, names)
            if part is None or isinstance(part, bytes):
                return None
            parts.append(str(part))
        return "".join(parts)
    return None


_FLAGS = {name: getattr(re, name) for name in ("I", "IGNORECASE", "S", "DOTALL", "A", "ASCII", "M", "MULTILINE", "X", "VERBOSE")}  # fmt: skip


def _flags(node: ast.expr | None) -> int:
    if node is None:
        return 0
    if isinstance(node, ast.Attribute):
        return _FLAGS.get(node.attr, 0)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _flags(node.left) | _flags(node.right)
    return 0


def _re_names(tree: ast.Module) -> tuple[set[str], dict[str, str]]:
    """The names `re` goes by (`import re as r`) and the functions imported
    from it (`from re import compile as c`), by local name."""
    modules = {"re"}
    functions: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {a.asname or a.name for a in node.names if a.name == "re"}
        elif isinstance(node, ast.ImportFrom) and node.module == "re":
            functions |= {a.asname or a.name: a.name for a in node.names if a.name in MATCHING}
    return modules, functions


def _re_calls(tree: ast.Module) -> Iterator[tuple[ast.Call, str]]:
    modules, functions = _re_names(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id in modules
            and func.attr in MATCHING
        ):
            yield node, func.attr
        elif isinstance(func, ast.Name) and func.id in functions:
            yield node, functions[func.id]


def _compiled_names(tree: ast.Module) -> dict[int, str]:
    """id(re.compile call) -> the module-level name it is assigned to."""
    names = {}
    for stmt in tree.body:
        target = (
            stmt.targets[0] if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 else None
        )
        if isinstance(stmt, ast.AnnAssign):
            target = stmt.target
        value = getattr(stmt, "value", None)
        if isinstance(target, ast.Name) and isinstance(value, ast.Call):
            names[id(value)] = target.id
    return names


def _methods_used(tree: ast.Module, name: str) -> set[str]:
    return {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == name
    }


def _searched(tree: ast.Module, call: ast.Call, function: str, names: dict[int, str]) -> bool:
    if function != "compile":
        return function not in ANCHORED_METHODS
    used = _methods_used(tree, names[id(call)]) if id(call) in names else set()
    return not used or not used <= ANCHORED_METHODS


def _allowed(lines: list[str], call: ast.Call) -> bool:
    first = max(call.lineno - 2, 0)
    end = call.end_lineno or call.lineno
    return any(ALLOW.search(line) for line in lines[first:end])


def find_offenders(source: str) -> list[tuple[int, str]]:
    """(line, problem) for each risky literal pattern without an allow marker."""
    tree = ast.parse(source)
    constants = _constants(tree)
    names = _compiled_names(tree)
    lines = source.splitlines()
    offenders = []
    for call, function in _re_calls(tree):
        pattern_arg = call.args[0] if call.args else None
        flag_arg = call.args[1] if function == "compile" and len(call.args) > 1 else None
        flag_arg = next((k.value for k in call.keywords if k.arg == "flags"), flag_arg)
        pattern = _literal(pattern_arg, constants) if pattern_arg is not None else None
        if not isinstance(pattern, str | bytes) or _allowed(lines, call):
            continue
        searched = _searched(tree, call, function, names)
        for problem in find_problems(pattern, _flags(flag_arg), searched):
            offenders.append((call.lineno, problem))
    return offenders


def main(paths: list[str]) -> int:
    rc = 0
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            source = fh.read()
        for line, problem in sorted(find_offenders(source)):
            print(
                f"{path}:{line}: regex can backtrack for seconds (ReDoS, K441): {problem}.\n{FIX}",
                file=sys.stderr,
            )
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

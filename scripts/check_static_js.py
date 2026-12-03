"""Fail when a static script can put a name in the global scope (K372).

Classic scripts share one global scope. In K360.1, `function focusables` in
`labels.js`, declared in a loose `{ }` block in sloppy mode, landed on
`window` and silently replaced the function of the same name in `modal.js`:
Tab in the card walked the wrong list. So every `.js` under `apps/*/static`
and `core/static` must be one of:

- a classic script whose only statement is one IIFE, strict: the last
  function of the IIFE (the one that holds the code; the factory in the UMD
  pattern) starts with `"use strict"`, or the file starts with it;
- an ES module (`import`/`export` at the top level): it has its own scope.

A name another file or a template needs goes out explicitly, `window.X = ...`.

Files under a `static/vendor/` folder are skipped (K90.1): they are
byte-for-byte third-party copies (htmx declares `var htmx` on purpose), pinned
by sha256 in core/test_vendored_assets.py instead.

    uv run python scripts/check_static_js.py <file.js> ...
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import NamedTuple

FIX = (
    "code outside a strict IIFE becomes a global and can silently replace another "
    "script's function of the same name (K360.1: labels.js's `focusables` "
    "overrode modal.js's).\n"
    "  Fix: wrap the whole file in\n"
    '    (function () {\n      "use strict";\n      ...\n    })();\n'
    "  and export only what other files or templates call, explicitly: "
    "`window.Name = name;`."
)

PUNCTUATORS = "()[]{};,"
# After these a `/` starts a regex literal, otherwise it divides.
REGEX_AFTER_WORDS = frozenset(
    {"return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw"}
    | {"case", "do", "else", "yield", "await"}
)
OPENERS = {"(": ")", "[": "]", "{": "}"}


class Token(NamedTuple):
    kind: str  # "punct", "word", "string", "op"
    value: str
    line: int


class _Lexer:
    """Just enough of JavaScript to find the top level: strings, templates,
    comments and regex literals are skipped so their brackets do not count."""

    def __init__(self, source: str) -> None:
        self.src = source
        self.pos = 0
        self.line = 1
        self.tokens: list[Token] = []
        self.braces: list[str] = []  # "{" or "${" (a template substitution)

    def _advance(self, count: int) -> str:
        text = self.src[self.pos : self.pos + count]
        self.line += text.count("\n")
        self.pos += count
        return text

    def _skip_until(self, end: str) -> None:
        found = self.src.find(end, self.pos)
        self._advance((found if found >= 0 else len(self.src)) - self.pos + len(end))

    def _quoted(self, quote: str) -> str:
        start = self.pos
        self._advance(1)
        while self.pos < len(self.src) and self.src[self.pos] != quote:
            self._advance(2 if self.src[self.pos] == "\\" else 1)
        self._advance(1)
        return self.src[start + 1 : self.pos - 1]

    def _template(self) -> None:
        """From after a backtick or a substitution's `}` to the closing backtick or `${`."""
        while self.pos < len(self.src):
            char = self.src[self.pos]
            if char == "\\":
                self._advance(2)
            elif char == "`":
                self._advance(1)
                return
            elif self.src.startswith("${", self.pos):
                self._advance(2)
                self.braces.append("${")
                return
            else:
                self._advance(1)

    def _regex(self) -> None:
        self._advance(1)
        in_class = False
        while self.pos < len(self.src):
            char = self.src[self.pos]
            if char == "\\":
                self._advance(2)
                continue
            self._advance(1)
            if char == "[":
                in_class = True
            elif char == "]":
                in_class = False
            elif char == "/" and not in_class:
                break
        while self.pos < len(self.src) and self.src[self.pos].isalpha():
            self._advance(1)

    def _regex_allowed(self) -> bool:
        if not self.tokens:
            return True
        last = self.tokens[-1]
        if last.kind == "word":
            return last.value in REGEX_AFTER_WORDS
        return last.kind == "op" or last.value not in ")]"

    def _emit(self, kind: str, value: str, line: int) -> None:
        self.tokens.append(Token(kind, value, line))

    def _close_brace(self) -> None:
        opened = self.braces.pop() if self.braces else "{"
        if opened == "${":
            self._advance(1)
            self._template()
            self._emit("string", "", self.line)
        else:
            self._emit("punct", "}", self.line)
            self._advance(1)

    def _word(self) -> None:
        start, line = self.pos, self.line
        while self.pos < len(self.src) and (
            self.src[self.pos].isalnum() or self.src[self.pos] in "_$"
        ):
            self._advance(1)
        self._emit("word", self.src[start : self.pos], line)

    def _skip_trivia(self, char: str) -> bool:
        if char.isspace():
            self._advance(1)
        elif self.src.startswith("//", self.pos):
            self._skip_until("\n")
        elif self.src.startswith("/*", self.pos):
            self._skip_until("*/")
        else:
            return False
        return True

    def _literal(self, char: str, line: int) -> bool:
        if char in "\"'":
            self._emit("string", self._quoted(char), line)
        elif char == "`":
            self._advance(1)
            self._template()
            self._emit("string", "", line)
        elif char == "/" and self._regex_allowed():
            self._regex()
            self._emit("string", "", line)
        else:
            return False
        return True

    def _code(self, char: str, line: int) -> None:
        if char == "}":
            self._close_brace()
            return
        if char == "{":
            self.braces.append("{")
        if char.isalnum() or char in "_$":
            self._word()
            return
        kind, width = ("punct", 1) if char in PUNCTUATORS else ("op", 1)
        if self.src.startswith("=>", self.pos):
            width = 2
        self._emit(kind, self._advance(width), line)

    def run(self) -> list[Token]:
        while self.pos < len(self.src):
            char, line = self.src[self.pos], self.line
            if not self._skip_trivia(char) and not self._literal(char, line):
                self._code(char, line)
        return self.tokens


def _module(tokens: list[Token]) -> bool:
    """`import`/`export` starting a top-level statement (not `import(...)`)."""
    depth = 0
    for index, token in enumerate(tokens):
        if token.kind == "punct" and token.value in OPENERS:
            depth += 1
        elif token.kind == "punct" and token.value in ")]}":
            depth -= 1
        elif depth == 0 and token.value in ("import", "export") and token.kind == "word":
            after = tokens[index + 1] if index + 1 < len(tokens) else None
            if not (after and after.value == "("):
                return True
    return False


def _strict_at(tokens: list[Token], index: int) -> bool:
    return index < len(tokens) and tokens[index] == Token(
        "string", "use strict", tokens[index].line
    )


def _group_end(tokens: list[Token], start: int) -> int | None:
    """Index of the bracket that closes the one at `start`, None when unbalanced."""
    depth = 0
    for index in range(start, len(tokens)):
        token = tokens[index]
        if token.kind != "punct":
            continue
        if token.value in OPENERS:
            depth += 1
        elif token.value in ")]}":
            depth -= 1
            if depth == 0:
                return index
    return None


def _body_starts(tokens: list[Token], start: int, end: int) -> list[int]:
    """Where the bodies of the functions written directly in tokens[start:end] begin:
    the `{` after a parameter list or an arrow, one bracket deep."""
    starts, depth = [], 0
    for index in range(start, end):
        token = tokens[index]
        if token.kind == "punct" and token.value in OPENERS:
            before = tokens[index - 1]
            if depth == 1 and token.value == "{" and before.value in (")", "=>"):
                starts.append(index + 1)
            depth += 1
        elif token.kind == "punct" and token.value in ")]}":
            depth -= 1
    return starts


def _iife_problem(tokens: list[Token], start: int) -> int | None:
    """The line of the first token that is not part of one strict IIFE, or None."""
    first = tokens[start] if start < len(tokens) else None
    if first is None or first.value != "(":
        return first.line if first else 1
    callee_end = _group_end(tokens, start)
    if callee_end is None or tokens[start + 1].value not in ("function", "(", "async"):
        return first.line
    call = callee_end + 1
    if call >= len(tokens) or tokens[call].value != "(":
        return first.line
    call_end = _group_end(tokens, call)
    if call_end is None:
        return first.line
    rest = call_end + 1
    if rest < len(tokens) and tokens[rest].value == ";":
        rest += 1
    if rest < len(tokens):
        return tokens[rest].line
    bodies = _body_starts(tokens, start, call_end + 1)
    file_strict = start > 0
    if not file_strict and not (bodies and _strict_at(tokens, bodies[-1])):
        return first.line
    return None


def find_problem(source: str) -> tuple[int, str] | None:
    """(line, why) of the first thing that can reach the global scope, or None."""
    tokens = _Lexer(source).run()
    if _module(tokens):
        return None
    start = 0
    if _strict_at(tokens, 0):
        start = 2 if len(tokens) > 1 and tokens[1].value == ";" else 1
    line = _iife_problem(tokens, start)
    return None if line is None else (line, FIX)


def main(paths: list[str]) -> int:
    rc = 0
    for path in paths:
        if "/static/vendor/" in Path(path).as_posix():
            continue
        with open(path, encoding="utf-8") as fh:
            problem = find_problem(fh.read())
        if problem:
            print(f"{path}:{problem[0]}: {problem[1]}", file=sys.stderr)
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""Mapping templates (ADR-002): free text with `{json.path}` placeholders.

A path walks the payload one part at a time: a key of an object, or a
numeric index of a list (`{answers.0.text}`). `{{` and `}}` are literal
braces. One helper, `{@answers}`, lists a form's answers (Typeform, Tally;
K134.4). That is the whole language on purpose: no expressions, filters or
`eval`, so a template can never run anything (K134, decision 8).
"""

from dataclasses import dataclass

from apps.integrations.domain.answers import form_answers
from apps.integrations.domain.exceptions import InvalidTemplate
from apps.integrations.domain.json_text import as_text

UNCLOSED = "Close every { with a }, or write {{ for a literal {."
UNOPENED = "Open every } with a {, or write }} for a literal }."
EMPTY_PATH = "Write a path between { and }, like {data.title}."
ANSWERS_HELPER = "@answers"


@dataclass(frozen=True)
class Rendered:
    """A template's text for one payload, and the paths it named that the
    payload does not have (each once, in order), so a preview can warn."""

    text: str
    missing: tuple[str, ...]


@dataclass(frozen=True)
class _Path:
    source: str
    parts: tuple[str, ...]


def check_template(template: str) -> None:
    """Raises InvalidTemplate when `template` cannot be rendered."""
    _parse(template)


def render(template: str, payload: object, *, limit: int | None = None) -> Rendered:
    """`template` with each path replaced by its value in `payload`: text
    as is, numbers and booleans as JSON, objects and lists as compact JSON,
    null and missing paths as nothing. Raises InvalidTemplate.

    With `limit`, the text stops at that many characters, and nothing past
    it is built: a short template repeating a big value must not cost the
    product of the two in memory (K134.1 review: 1,666 copies of a 256 KB
    value peaked at 543 MB). Every path is still looked up, so `missing`
    stays complete.
    """
    room = limit
    text: list[str] = []
    missing: list[str] = []
    for piece in _parse(template):
        if isinstance(piece, _Path):
            found, value = _value(payload, piece)
            if not found and piece.source not in missing:
                missing.append(piece.source)
            if not found or room == 0:
                continue
            piece = as_text(value)
        if room is not None:
            piece = piece[:room]
            room -= len(piece)
        text.append(piece)
    return Rendered("".join(text), tuple(missing))


def value_at(payload: object, path: str) -> object:
    """The value at a dotted path of `payload`, None when it is not there:
    how a preset reads a delivery's action or id (K134.4)."""
    return _lookup(payload, tuple(path.split(".")))[1]


def _parse(template: str) -> list[str | _Path]:
    """The template as literal text and paths, in order."""
    pieces: list[str | _Path] = []
    literal: list[str] = []
    i = 0
    while i < len(template):
        char = template[i]
        if template.startswith(("{{", "}}"), i):
            literal.append(char)
            i += 2
        elif char == "}":
            raise InvalidTemplate(UNOPENED)
        elif char == "{":
            end = template.find("}", i)
            if end == -1 or "{" in template[i + 1 : end]:
                raise InvalidTemplate(UNCLOSED)
            pieces.extend(("".join(literal), _path(template[i + 1 : end].strip())))
            literal = []
            i = end + 1
        else:
            literal.append(char)
            i += 1
    pieces.append("".join(literal))
    return pieces


def _path(source: str) -> _Path:
    if not source:
        raise InvalidTemplate(EMPTY_PATH)
    if source.startswith("@") and source != ANSWERS_HELPER:
        raise InvalidTemplate(f"Unknown helper {{{source}}}: the only one is {{{ANSWERS_HELPER}}}.")
    parts = tuple(source.split("."))
    if "" in parts:
        raise InvalidTemplate(f"A path cannot have an empty part: {{{source}}}.")
    return _Path(source, parts)


def _value(payload: object, path: _Path) -> tuple[bool, object]:
    if path.source == ANSWERS_HELPER:
        answers = form_answers(payload)
        return answers is not None, answers
    return _lookup(payload, path.parts)


def _lookup(payload: object, parts: tuple[str, ...]) -> tuple[bool, object]:
    """(True, value) at the path, or (False, None) when it is not there."""
    value = payload
    for part in parts:
        if isinstance(value, dict) and part in value:
            value = value[part]
        # A list index, not an id (0 is the first item): ASCII digits only,
        # since "²".isdigit() is True and int("²") raises (K192).
        elif (
            isinstance(value, list) and part.isascii() and part.isdigit() and int(part) < len(value)
        ):
            value = value[int(part)]
        else:
            return False, None
    return True, value

"""A card's field values (K257.2): what a card fills in for each of its
board's fields (apps/boards/domain/card_fields.py). Pure rules, shared by
update_task and create_task.

A value is stored as text in a canonical form per type, so the same value
sent twice (" Ana ", "Ana"; 3, "3.0") compares equal and a replay writes
nothing (CLAUDE.md, "Idempotency"). null or a blank string clears it."""

import re
import string
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from apps.boards.domain.card_fields import FieldSpec, FieldType
from apps.tasks.domain.exceptions import InvalidFieldValue
from apps.tasks.domain.field_chips import url_chip

TEXT_MAX_LENGTH = 200
LONG_TEXT_MAX_LENGTH = 5000
URL_MAX_LENGTH = 2000
# Up to 15 digits round-trips through a JSON number (a double) unchanged.
NUMBER_MAX_DIGITS = 15
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# What a field's value changes to: the stored text, or None when cleared.
FieldChange = tuple[FieldSpec, str | None]


@dataclass(frozen=True)
class CardField:
    """A field as the open card edits it (K257.3): its stored value, which
    is already what its input takes (a date as YYYY-MM-DD, a number
    canonical), or "" when empty."""

    spec: FieldSpec
    value: str

    @property
    def shown(self) -> str:
        """What its read mode shows (K268): a link as its chip reads
        ("PR #339", or the host), a date as "Nov 28, 2026", the rest as
        stored; "" when empty."""
        if not self.value:
            return ""
        if self.spec.type is FieldType.URL:
            return url_chip(self.spec, self.value).text
        return value_label(self.spec.type, self.value)


@dataclass(frozen=True)
class CardFields:
    """The open card's fields, in the board's order: the long texts sit
    under the description, the rest in the Fields rail."""

    rail: tuple[CardField, ...]
    long: tuple[CardField, ...]

    def find(self, key: str) -> CardField | None:
        return next((f for f in (*self.rail, *self.long) if f.spec.key == key), None)


def _text(spec: FieldSpec, raw: object) -> str:
    if not isinstance(raw, str):
        raise InvalidFieldValue(f"“{spec.name}” takes text.")
    if "\x00" in raw:
        raise InvalidFieldValue(f"“{spec.name}” cannot contain a NUL character.")
    return raw.strip()


def _at_most(spec: FieldSpec, value: str, length: int) -> str:
    if len(value) > length:
        raise InvalidFieldValue(f"“{spec.name}” is at most {length} characters.")
    return value


def _one_line(spec: FieldSpec, value: str) -> str:
    return _at_most(spec, " ".join(value.split()), TEXT_MAX_LENGTH)


def _long_text(spec: FieldSpec, value: str) -> str:
    # Inner line breaks are the author's formatting, as in a description.
    return _at_most(spec, value, LONG_TEXT_MAX_LENGTH)


def _url(spec: FieldSpec, value: str) -> str:
    _at_most(spec, value, URL_MAX_LENGTH)
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc or any(c.isspace() for c in value):
        raise InvalidFieldValue(f"“{spec.name}” takes an http(s) link.")
    return value


def _date(spec: FieldSpec, value: str) -> str:
    error = InvalidFieldValue(f"“{spec.name}” takes a date as YYYY-MM-DD.")
    # fromisoformat alone also takes "20261128" and week dates.
    if not _ISO_DATE.match(value):
        raise error
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:  # a day that does not exist: 2026-02-30
        raise error from None


def _select(spec: FieldSpec, value: str) -> str:
    wanted = " ".join(value.split()).lower()
    for option in spec.options:
        if option.lower() == wanted:
            return option
    raise InvalidFieldValue(f"“{spec.name}” takes one of: {', '.join(spec.options)}.")


_TEXT_TYPES: dict[FieldType, Callable[[FieldSpec, str], str]] = {
    FieldType.TEXT: _one_line,
    FieldType.LONG_TEXT: _long_text,
    FieldType.URL: _url,
    FieldType.DATE: _date,
    FieldType.SELECT: _select,
}


def _number(spec: FieldSpec, raw: object) -> str:
    # bool is an int in Python; JSON `true` is not a number.
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise InvalidFieldValue(f"“{spec.name}” takes a number.")
    try:
        number = Decimal(str(raw).strip())
    except InvalidOperation:
        raise InvalidFieldValue(f"“{spec.name}” takes a number.") from None
    if not number.is_finite():
        raise InvalidFieldValue(f"“{spec.name}” takes a number.")
    stored = format(number.normalize(), "f")
    if sum(c in string.digits for c in stored) > NUMBER_MAX_DIGITS:
        raise InvalidFieldValue(f"“{spec.name}” takes up to {NUMBER_MAX_DIGITS} digits.")
    return stored


def _is_blank(raw: object) -> bool:
    return raw is None or (isinstance(raw, str) and not raw.strip())


def parse_value(spec: FieldSpec, raw: object) -> str | None:
    """The stored form of `raw` for `spec`, or None to clear it. Raises
    InvalidFieldValue for a value the field's type does not take."""
    if _is_blank(raw):
        return None
    if spec.type is FieldType.NUMBER:
        return _number(spec, raw)
    return _TEXT_TYPES[spec.type](spec, _text(spec, raw))


def field_changes(
    fields: Sequence[FieldSpec],
    archived: Collection[str],
    current: Mapping[str, str],
    raw: Mapping[str, object],
) -> tuple[FieldChange, ...]:
    """The values in `raw` (by key) that differ from the card's `current`
    ones, in the board's field order: an empty tuple when the call changes
    nothing. `fields` are the board's active fields, `archived` the keys of
    its archived ones, which take no value (not even a clear).

    Raises InvalidFieldValue for the first bad key or value: the whole
    call is refused."""
    active = {field.key for field in fields}
    for key in raw:
        if key in archived:
            raise InvalidFieldValue(f"The field “{key}” is archived.")
        if key not in active:
            raise InvalidFieldValue(f"This board has no field “{key}”. get_board lists its fields.")
    changes = []
    for field in fields:
        if field.key in raw:
            value = parse_value(field, raw[field.key])
            if value != current.get(field.key):
                changes.append((field, value))
    return tuple(changes)


def value_json(type: FieldType, stored: str) -> str | int | float:
    """How a read answers a stored value: a number as a JSON number, the
    rest as stored (a date as YYYY-MM-DD)."""
    if type is not FieldType.NUMBER:
        return stored
    number = Decimal(stored)
    return int(number) if number == number.to_integral_value() else float(number)


def value_label(type: FieldType, stored: str) -> str:
    """How the timeline writes a value: a date as "Nov 28, 2026"."""
    if type is not FieldType.DATE:
        return stored
    day = date.fromisoformat(stored)
    return f"{day:%b} {day.day}, {day.year}"

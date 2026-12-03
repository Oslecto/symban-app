"""A board's card fields (K257): what each card of the board can fill in,
beyond its title and description. Pure rules; the values come in K257.2.

The list a board keeps is its whole final state: the settings page and
the MCP `update_board(fields=[...])` both send every field, in order, and
a field left out is archived with its values (never deleted)."""

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from apps.boards.domain.exceptions import (
    CardFieldTypeChanged,
    InvalidCardFields,
    RemovedFieldRetyped,
)

MAX_FIELDS = 20
MAX_ON_CARD = 3
MAX_OPTIONS = 20
NAME_MAX_LENGTH = 40
OPTION_MAX_LENGTH = 40
KEY_MAX_LENGTH = 40
_KEY = re.compile(rf"^[a-z0-9_]{{1,{KEY_MAX_LENGTH}}}$")


class FieldType(StrEnum):
    TEXT = "text"
    LONG_TEXT = "long_text"
    URL = "url"
    DATE = "date"
    NUMBER = "number"
    SELECT = "select"


# What the settings page calls each type.
TYPE_LABELS = {
    FieldType.TEXT: "Text",
    FieldType.LONG_TEXT: "Long text",
    FieldType.URL: "Link",
    FieldType.DATE: "Date",
    FieldType.NUMBER: "Number",
    FieldType.SELECT: "Select",
}


@dataclass(frozen=True)
class FieldInput:
    """A field as a caller sends it: not yet checked. No key: the key
    comes from the name."""

    name: str
    type: str
    key: str | None = None
    options: tuple[str, ...] = ()
    on_card: bool = False


@dataclass(frozen=True)
class FieldSpec:
    """A checked field. `key` is what the values hang on (K257.2), so it
    outlives a rename."""

    key: str
    name: str
    type: FieldType
    options: tuple[str, ...] = ()
    on_card: bool = False

    @property
    def type_label(self) -> str:
        return TYPE_LABELS[self.type]


@dataclass(frozen=True)
class StoredField:
    """A field as the board keeps it, archived or not: its row id is what
    a card's values point at (K257.2)."""

    id: int
    spec: FieldSpec
    archived: bool


def field_key(name: str) -> str:
    """The key a name gives: lowercase ASCII words joined by "_"
    ("Estimate (days)" -> "estimate_days"). A name with none ("期限")
    gives "field_" and a hash of it: the settings page has no key input,
    so every name must give a key, the same one each time. The hash is of
    the casefolded name, so "Срок" and "срок" share a key as "Due" and
    "due" do."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    key = re.sub(r"[^a-z0-9]+", "_", ascii_name.lower()).strip("_")[:KEY_MAX_LENGTH]
    return key or f"field_{hashlib.sha256(name.casefold().encode()).hexdigest()[:8]}"


def parse_fields(fields: Sequence[FieldInput]) -> tuple[FieldSpec, ...]:
    """Check a board's whole field list. Raises InvalidCardFields."""
    if len(fields) > MAX_FIELDS:
        raise InvalidCardFields(f"A board has up to {MAX_FIELDS} fields.")
    specs = tuple(_parse_field(field) for field in fields)
    _check_unique(specs)
    if sum(spec.on_card for spec in specs) > MAX_ON_CARD:
        raise InvalidCardFields(f"Up to {MAX_ON_CARD} fields show on the card.")
    return specs


def _parse_field(field: FieldInput) -> FieldSpec:
    name = " ".join(field.name.split())
    if not name:
        raise InvalidCardFields("Field name is required.")
    if len(name) > NAME_MAX_LENGTH:
        raise InvalidCardFields(f"Field name is at most {NAME_MAX_LENGTH} characters.")
    if field.type not in FieldType:
        raise InvalidCardFields(f"Unknown field type: {field.type}.")
    type = FieldType(field.type)
    key = field_key(name) if field.key is None else field.key
    if not _KEY.match(key):
        raise InvalidCardFields(f"Give the field “{name}” a key: letters, digits or _.")
    if type is FieldType.LONG_TEXT and field.on_card:
        raise InvalidCardFields("A long text field never shows on the card.")
    options = _parse_options(name, type, field.options)
    return FieldSpec(key=key, name=name, type=type, options=options, on_card=field.on_card)


def _parse_options(name: str, type: FieldType, options: tuple[str, ...]) -> tuple[str, ...]:
    if type is not FieldType.SELECT:
        if options:
            raise InvalidCardFields("Only a select field takes options.")
        return ()
    if not 1 <= len(options) <= MAX_OPTIONS:
        raise InvalidCardFields(f"Give the field “{name}” 1 to {MAX_OPTIONS} options.")
    cleaned = tuple(" ".join(option.split()) for option in options)
    if any(not 1 <= len(option) <= OPTION_MAX_LENGTH for option in cleaned):
        raise InvalidCardFields(f"Each option of “{name}” is 1 to {OPTION_MAX_LENGTH} characters.")
    repeated = _first_repeated(option.lower() for option in cleaned)
    if repeated is not None:
        raise InvalidCardFields(f"The options of “{name}” repeat “{repeated}”.")
    return cleaned


def _check_unique(specs: tuple[FieldSpec, ...]) -> None:
    name = _first_repeated(spec.name.lower() for spec in specs)
    if name is not None:
        raise InvalidCardFields(f"Two fields are named “{name}”.")
    key = _first_repeated(spec.key for spec in specs)
    if key is not None:
        raise InvalidCardFields(f"Two fields have the key “{key}”.")


def _first_repeated(values: Iterable[str]) -> str | None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            return value
        seen.add(value)
    return None


@dataclass(frozen=True)
class KnownField:
    """A key the board already has: its type, and whether it is archived."""

    type: FieldType
    archived: bool


def check_type_changes(
    known: Mapping[str, KnownField], fields: Sequence[FieldSpec], *, drop_old_values: bool
) -> frozenset[str]:
    """The keys of `fields` that come back with another type (K444). An
    active field keeps its type: its values are in use. A removed one may
    come back as another type, without its old values (never read as the
    new type), once the caller confirms with `drop_old_values`.

    Raises CardFieldTypeChanged for an active field, RemovedFieldRetyped
    for a removed one not confirmed."""
    retyped = set()
    for field in fields:
        stored = known.get(field.key)
        if stored is None or stored.type is field.type:
            continue
        old = TYPE_LABELS[stored.type].lower()
        if not stored.archived:
            raise CardFieldTypeChanged(
                f"“{field.name}” is a {old} field and stays one. Give a new field another name."
            )
        if not drop_old_values:
            raise RemovedFieldRetyped(
                f"“{field.name}” was a {old} field; its old values will be dropped."
            )
        retyped.add(field.key)
    return frozenset(retyped)


# The settings page's edits: each one makes the next whole list.


def without_field(fields: tuple[FieldSpec, ...], key: str) -> tuple[FieldSpec, ...]:
    return tuple(field for field in fields if field.key != key)


def with_field_on_card(
    fields: tuple[FieldSpec, ...], key: str, *, on_card: bool
) -> tuple[FieldSpec, ...]:
    return tuple(replace(f, on_card=on_card) if f.key == key else f for f in fields)


def with_field_moved(fields: tuple[FieldSpec, ...], key: str, offset: int) -> tuple[FieldSpec, ...]:
    """Move a field `offset` places (-1 up, 1 down), staying in the list."""
    order = list(fields)
    index = next(i for i, field in enumerate(order) if field.key == key)
    target = min(max(index + offset, 0), len(order) - 1)
    order.insert(target, order.pop(index))
    return tuple(order)

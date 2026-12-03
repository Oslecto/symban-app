"""Filtering a board's tasks by their card field values (K276). Pure rules,
shared by the MCP `list_tasks` tool and the board's filter.

One condition per field, ANDed across fields: select "is any of", text and
link "contains" (any case), number and date "between" (inclusive, each
side optional), and "has a value" / "is empty" for every type. Values are
compared in the stored form of field_values.parse_value, so "high" finds
"High" and 3.0 finds 3."""

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from apps.boards.domain.card_fields import FieldSpec, FieldType
from apps.tasks.domain.exceptions import InvalidFieldFilter, InvalidFieldValue
from apps.tasks.domain.field_values import TEXT_MAX_LENGTH, parse_value

_TEXT_TYPES = frozenset({FieldType.TEXT, FieldType.LONG_TEXT, FieldType.URL})
_RANGE_TYPES = frozenset({FieldType.NUMBER, FieldType.DATE})
_SHAPES = ({"is"}, {"in"}, {"has"}, {"min"}, {"max"}, {"min", "max"})


class Condition(StrEnum):
    SET = "set"
    EMPTY = "empty"
    ANY_OF = "in"
    CONTAINS = "has"
    RANGE = "range"


def _ordered(type: FieldType, stored: str) -> Decimal:
    """A stored number or date as a number to compare: "10" is above "9",
    and a date is its day number."""
    if type is FieldType.DATE:
        return Decimal(date.fromisoformat(stored).toordinal())
    return Decimal(stored)


@dataclass(frozen=True)
class FieldFilter:
    """One field's condition, its values already in the stored form:
    `options` for ANY_OF (in the field's order), `text` for CONTAINS,
    `low`/`high` for RANGE (None is an open side)."""

    spec: FieldSpec
    condition: Condition
    options: tuple[str, ...] = ()
    text: str = ""
    low: str | None = None
    high: str | None = None

    def matches(self, stored: str | None) -> bool:
        """Whether a card whose value is `stored` (None when empty) passes."""
        if self.condition is Condition.EMPTY:
            return stored is None
        if stored is None:
            return False
        if self.condition is Condition.ANY_OF:
            return stored in self.options
        if self.condition is Condition.CONTAINS:
            return self.text.casefold() in stored.casefold()
        if self.condition is Condition.RANGE:
            value = _ordered(self.spec.type, stored)
            return (self.low is None or _ordered(self.spec.type, self.low) <= value) and (
                self.high is None or value <= _ordered(self.spec.type, self.high)
            )
        return True  # SET

    def as_json(self) -> dict[str, object]:
        """The filter as list_tasks takes it, in canonical form."""
        if self.condition is Condition.ANY_OF:
            return {"in": list(self.options)}
        if self.condition is Condition.CONTAINS:
            return {"has": self.text}
        if self.condition is Condition.RANGE:
            sides = {"min": self.low, "max": self.high}
            return {side: value for side, value in sides.items() if value is not None}
        return {"is": self.condition.value}


@dataclass(frozen=True)
class TaskIds:
    """What a set of filters leaves of a board as task ids: only `ids`, or
    with `exclude` every task but them."""

    ids: frozenset[int]
    exclude: bool

    def passes(self, task_id: int) -> bool:
        return (task_id in self.ids) != self.exclude


def _is(spec: FieldSpec, value: object) -> FieldFilter:
    if value not in (Condition.SET.value, Condition.EMPTY.value):
        raise InvalidFieldFilter(f"“{spec.name}” takes is: set or empty.")
    return FieldFilter(spec, Condition(value))


def _stored(spec: FieldSpec, raw: object, error: str) -> str:
    try:
        value = parse_value(spec, raw)
    except InvalidFieldValue as exc:
        raise InvalidFieldFilter(str(exc)) from None
    if value is None:
        raise InvalidFieldFilter(error)
    return value


def _any_of(spec: FieldSpec, value: object) -> FieldFilter:
    if spec.type is not FieldType.SELECT:
        raise InvalidFieldFilter(f"“{spec.name}” takes in only as a select field.")
    error = f"“{spec.name}” takes in as a list of its options."
    if not isinstance(value, list) or not value:
        raise InvalidFieldFilter(error)
    chosen = {_stored(spec, option, error) for option in value}
    return FieldFilter(
        spec, Condition.ANY_OF, options=tuple(o for o in spec.options if o in chosen)
    )


def _contains(spec: FieldSpec, value: object) -> FieldFilter:
    if spec.type not in _TEXT_TYPES:
        raise InvalidFieldFilter(f"“{spec.name}” takes has only as a text or link field.")
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise InvalidFieldFilter(f"“{spec.name}” takes has as text.")
    text = value.strip()
    if len(text) > TEXT_MAX_LENGTH:
        raise InvalidFieldFilter(f"“{spec.name}” takes has up to {TEXT_MAX_LENGTH} characters.")
    return FieldFilter(spec, Condition.CONTAINS, text=text)


def _range(spec: FieldSpec, condition: Mapping[str, object]) -> FieldFilter:
    if spec.type not in _RANGE_TYPES:
        raise InvalidFieldFilter(f"“{spec.name}” takes min and max only as a number or date field.")
    error = f"“{spec.name}” takes min and max as values."
    low, high = (
        _stored(spec, condition[side], error) if side in condition else None
        for side in ("min", "max")
    )
    if (
        low is not None
        and high is not None
        and _ordered(spec.type, low) > _ordered(spec.type, high)
    ):
        raise InvalidFieldFilter(f"“{spec.name}” takes min up to max.")
    return FieldFilter(spec, Condition.RANGE, low=low, high=high)


def parse_one(spec: FieldSpec, condition: object) -> FieldFilter:
    """One field's condition, as list_tasks takes it. Raises InvalidFieldFilter."""
    if not isinstance(condition, dict) or set(condition) not in _SHAPES:
        raise InvalidFieldFilter(
            f"Filter “{spec.name}” with one of {{is}}, {{in}}, {{has}}, {{min, max}}."
        )
    if "is" in condition:
        return _is(spec, condition["is"])
    if "in" in condition:
        return _any_of(spec, condition["in"])
    if "has" in condition:
        return _contains(spec, condition["has"])
    return _range(spec, condition)


def parse_field_filters(
    fields: Sequence[FieldSpec], archived: Collection[str], raw: Mapping[str, object]
) -> tuple[FieldFilter, ...]:
    """The filters `raw` (by key) asks for, in the board's field order.
    `fields` are the board's active fields, `archived` the keys of its
    archived ones, which cannot be filtered on. Raises InvalidFieldFilter
    for the first bad key or condition."""
    active = {field.key for field in fields}
    for key in raw:
        if key in archived:
            raise InvalidFieldFilter(f"The field “{key}” is archived.")
        if key not in active:
            raise InvalidFieldFilter(
                f"This board has no field “{key}”. get_board lists its fields."
            )
    return tuple(parse_one(field, raw[field.key]) for field in fields if field.key in raw)


def task_matches(filters: Sequence[FieldFilter], values: Mapping[str, str]) -> bool:
    """Whether a card with `values` (by key; a missing key is empty) passes
    every filter."""
    return all(f.matches(values.get(f.spec.key)) for f in filters)


def matching_task_ids(
    filters: Sequence[FieldFilter], values: Mapping[int, Mapping[str, str]]
) -> TaskIds:
    """The tasks that pass, from the values (by task id) of the tasks that
    have any. A task left out of `values` has none, so it passes only when
    every filter is "is empty": then the answer names the tasks that fail."""
    if all(f.condition is Condition.EMPTY for f in filters):
        failing = (task for task, row in values.items() if not task_matches(filters, row))
        return TaskIds(frozenset(failing), exclude=True)
    passing = (task for task, row in values.items() if task_matches(filters, row))
    return TaskIds(frozenset(passing), exclude=False)


def filters_key(filters: Sequence[FieldFilter]) -> str:
    """The filters as one canonical string, "" for none: a page cursor
    remembers it, so a cursor of other filters is refused."""
    if not filters:
        return ""
    return json.dumps({f.spec.key: f.as_json() for f in filters}, separators=(",", ":"))

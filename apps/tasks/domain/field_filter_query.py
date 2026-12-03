"""The board's card field filter in its URL (K276.2): `f.<key>=set|empty`,
`f.<key>.in=<option>` (repeatable), `f.<key>.has=<text>`, `f.<key>.min=`
and `f.<key>.max=`. The same conditions as list_tasks' `fields`, read by
field_filters.parse_one, so a link and an agent get the same cards.

A link is not an agent's call: a key the board does not have (archived
fields included), a bad value or a mix of conditions drops that field
instead of failing, and the page redirects to `query_pairs`, as `labels=`
does. The Apply form names the condition in `f.<key>` (its radio), so
the inputs of the conditions not chosen are ignored."""

from collections.abc import Mapping, Sequence
from datetime import date

from apps.boards.domain.card_fields import FieldSpec, FieldType
from apps.tasks.domain.exceptions import InvalidFieldFilter
from apps.tasks.domain.field_chips import day_label
from apps.tasks.domain.field_filters import Condition, FieldFilter, parse_one

PREFIX = "f."
# What the Apply form's radio may name, and the inputs each one reads.
_NAMED = {"in": ("in",), "has": ("has",), "range": ("min", "max")}
_OPERATORS = ("in", "has", "min", "max")


def _sent(query: Mapping[str, Sequence[str]], name: str) -> list[str]:
    """The non-blank values of `name`: an empty input is not a condition."""
    return [value for value in query.get(name, ()) if value.strip()]


def _known_options(spec: FieldSpec, options: list[str]) -> list[str]:
    """A select's options the field has: an unknown one drops only itself."""
    known = []
    for option in options:
        try:
            parse_one(spec, {"in": [option]})
        except InvalidFieldFilter:
            continue
        known.append(option)
    return known


def _raw(spec: FieldSpec, query: Mapping[str, Sequence[str]]) -> dict[str, object] | None:
    """The field's condition as list_tasks takes it, or None when the URL
    gives none or more than one."""
    key = PREFIX + spec.key
    sent = {op: _sent(query, f"{key}.{op}") for op in _OPERATORS}
    named = _sent(query, key)
    if named:
        if len(named) != 1:
            return None
        if named[0] in (Condition.SET, Condition.EMPTY):
            return {"is": named[0]}
        if named[0] not in _NAMED:
            return None
        sent = {op: sent[op] for op in _NAMED[named[0]]}
    given = {op: values for op, values in sent.items() if values}
    if not given or ("in" in given and len(given) > 1):
        return None
    if "in" in given:
        return {"in": _known_options(spec, given["in"])}
    if any(len(values) > 1 for values in given.values()):
        return None
    return {op: values[0] for op, values in given.items()}


def _filter(spec: FieldSpec, query: Mapping[str, Sequence[str]]) -> FieldFilter | None:
    raw = _raw(spec, query)
    if raw is None:
        return None
    try:
        return parse_one(spec, raw)
    except InvalidFieldFilter:
        return None


def filters_from_query(
    fields: Sequence[FieldSpec], query: Mapping[str, Sequence[str]]
) -> tuple[FieldFilter, ...]:
    """The filters a board URL asks for, in the board's field order.
    `fields` are the board's active fields; anything else is dropped."""
    found = (_filter(spec, query) for spec in fields)
    return tuple(f for f in found if f is not None)


def query_pairs(filters: Sequence[FieldFilter]) -> list[tuple[str, str]]:
    """The filters as their canonical URL parameters, in order."""
    pairs: list[tuple[str, str]] = []
    for f in filters:
        key = PREFIX + f.spec.key
        if f.condition is Condition.ANY_OF:
            pairs += [(f"{key}.in", option) for option in f.options]
        elif f.condition is Condition.CONTAINS:
            pairs.append((f"{key}.has", f.text))
        elif f.condition is Condition.RANGE:
            sides = (("min", f.low), ("max", f.high))
            pairs += [(f"{key}.{side}", value) for side, value in sides if value is not None]
        else:
            pairs.append((key, f.condition.value))
    return pairs


def requested_pairs(query: Mapping[str, Sequence[str]]) -> list[tuple[str, str]]:
    """The `f.` parameters as the URL sent them, to compare with query_pairs."""
    return [(name, value) for name in query if name.startswith(PREFIX) for value in query[name]]


def _value(spec: FieldSpec, stored: str, today: date) -> str:
    if spec.type is FieldType.DATE:
        return day_label(date.fromisoformat(stored), today)
    return stored


def describe(filter: FieldFilter, today: date) -> str:
    """The condition as its chip says it after the field's name."""
    if filter.condition is Condition.SET:
        return "has a value"
    if filter.condition is Condition.EMPTY:
        return "is empty"
    if filter.condition is Condition.ANY_OF:
        return " or ".join(filter.options)
    if filter.condition is Condition.CONTAINS:
        return f"contains “{filter.text}”"
    low, high = (
        None if side is None else _value(filter.spec, side, today)
        for side in (filter.low, filter.high)
    )
    if low is not None and high is not None:
        return f"{low} \u2013 {high}"
    return f"≥ {low}" if low is not None else f"≤ {high}"

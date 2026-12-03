"""Checks MCP tool arguments against the tool's JSON Schema.

A deliberate subset of JSON Schema, enough for flat tool arguments, instead
of a dependency (CLAUDE.md, "Dependencies"). `SUPPORTED_KEYWORDS` lists what
is enforced; the registry contract test rejects a tool schema that uses
anything else, so a keyword is never silently ignored.
"""

import operator
from collections.abc import Callable
from typing import Any

from apps.mcp.tools.base import JSONObject

SUPPORTED_KEYWORDS = frozenset(
    {"type", "description", "properties", "required", "additionalProperties"}
)
SUPPORTED_PROPERTY_KEYWORDS = frozenset(
    {
        "type",
        "description",
        "enum",
        "minLength",
        "minimum",
        "maximum",
        "items",
        "minItems",
        "maxItems",
    }
)


class InvalidArguments(Exception):
    """The arguments do not match the tool's schema. The message names the
    offending argument and is shown to the agent."""


def _is_integer(value: Any) -> bool:
    # bool is an int subclass in Python; JSON `true` is not an integer.
    return isinstance(value, int) and not isinstance(value, bool)


_TYPE_CHECKS = {
    "integer": (_is_integer, "an integer"),
    "string": (lambda value: isinstance(value, str), "a string"),
    "boolean": (lambda value: isinstance(value, bool), "a boolean"),
    "array": (lambda value: isinstance(value, list), "an array"),
    # Only its type is checked here: the use case's domain parser validates
    # the keys and values (update_integration's action_rules, K134.4).
    "object": (lambda value: isinstance(value, dict), "an object"),
}
TYPE_NAMES = frozenset(_TYPE_CHECKS)


def nullable_type(rules: JSONObject) -> str | None:
    """The type of a `"type": [<type>, "null"]` property (the one union the
    subset supports, for "this, or explicitly nothing"), else None."""
    match rules["type"]:
        case [str() as name, "null"]:
            return name
        case _:
            return None


def _itself(value: Any) -> Any:
    return value


# Any here: a JSON value (a number, a string or a list), measured as is or
# by its length. keyword: (what is measured, the comparison that breaks it, the message).
_BOUNDS: dict[str, tuple[Callable[[Any], Any], Callable[[Any, Any], bool], str]] = {
    "minLength": (len, operator.lt, "must have at least {} character(s)"),
    "minimum": (_itself, operator.lt, "must be at least {}"),
    "maximum": (_itself, operator.gt, "must be at most {}"),
    "minItems": (len, operator.lt, "must have at least {} item(s)"),
    "maxItems": (len, operator.gt, "must have at most {} item(s)"),
}


def _check_bounds(name: str, rules: JSONObject, value: Any) -> None:
    for keyword, (measure, breaks, message) in _BOUNDS.items():
        if keyword in rules and breaks(measure(value), rules[keyword]):
            raise InvalidArguments(f"{name!r} {message.format(rules[keyword])}.")


def _check_property(name: str, rules: JSONObject, value: Any) -> None:
    nullable = nullable_type(rules)
    if nullable is not None:
        if value is None:
            return
        rules = {**rules, "type": nullable}
    is_type, type_label = _TYPE_CHECKS[rules["type"]]
    if not is_type(value):
        or_null = " or null" if nullable is not None else ""
        raise InvalidArguments(f"{name!r} must be {type_label}{or_null}.")
    if "enum" in rules and value not in rules["enum"]:
        choices = ", ".join(repr(choice) for choice in rules["enum"])
        raise InvalidArguments(f"{name!r} must be one of: {choices}.")
    _check_bounds(name, rules, value)
    # Each item is checked against `items` as if it were its own argument,
    # named by its index; nested arrays are not used by any tool.
    for index, item in enumerate(value if "items" in rules else ()):
        _check_property(f"{name}[{index}]", rules["items"], item)


def validate_arguments(schema: JSONObject, arguments: JSONObject) -> JSONObject:
    """Return `arguments` unchanged when they match `schema`; raise
    InvalidArguments on the first mismatch."""
    properties = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in arguments:
            raise InvalidArguments(f"{name!r} is required.")
    for name, value in arguments.items():
        if name not in properties:
            raise InvalidArguments(f"Unknown argument {name!r}.")
        _check_property(name, properties[name], value)
    return arguments

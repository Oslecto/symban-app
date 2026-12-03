import json


def as_text(value: object) -> str:
    """A JSON value as a template shows it: text as is, null as nothing,
    anything else as compact JSON."""
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

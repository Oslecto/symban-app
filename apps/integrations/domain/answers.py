"""The `{@answers}` template helper (K134.4): a form response as one
"Question: answer" line per answer, for the Typeform and Tally presets.

The payload's shape says which form it is: Typeform sends
`form_response` (answers point at `definition.fields` by id), Tally sends
`data.fields` (each with its label, and chosen options as ids of
`options`). Shapes documented at
https://www.typeform.com/developers/webhooks/example-payload/ and
https://tally.so/help/webhooks.
"""

from apps.integrations.domain.json_text import as_text

_UNNAMED = "Answer"


def form_answers(payload: object) -> str | None:
    """The response's answers, or None when the payload is neither form."""
    if not isinstance(payload, dict):
        return None
    typeform = payload.get("form_response")
    if isinstance(typeform, dict):
        return _typeform(typeform)
    data = payload.get("data")
    if isinstance(data, dict) and isinstance(data.get("fields"), list):
        return _tally(data["fields"])
    return None


def _typeform(response: dict[str, object]) -> str:
    definition = response.get("definition")
    fields = definition.get("fields") if isinstance(definition, dict) else None
    titles = _by_id(fields, "title")
    lines = []
    for answer in _objects(response.get("answers")):
        field = answer.get("field")
        field = field if isinstance(field, dict) else {}
        question = titles.get(_id(field.get("id"))) or field.get("ref") or field.get("id")
        lines.append(f"{as_text(question) or _UNNAMED}: {_typeform_value(answer)}")
    return "\n".join(lines)


def _typeform_value(answer: dict[str, object]) -> str:
    """An answer keeps its value under its own type's key (`text`,
    `choice`, `boolean`...)."""
    kind = answer.get("type")
    value = answer.get(kind) if isinstance(kind, str) else None
    if kind == "choice" and isinstance(value, dict):
        return as_text(value.get("label") or value.get("other"))
    if kind == "choices" and isinstance(value, dict):
        labels = value.get("labels")
        chosen = [*(labels if isinstance(labels, list) else []), value.get("other")]
        return ", ".join(as_text(label) for label in chosen if label)
    return _plain(value)


def _tally(fields: list[object]) -> str:
    lines = []
    for field in _objects(fields):
        value = field.get("value")
        if value is None:  # left unanswered
            continue
        label = as_text(field.get("label")) or _UNNAMED
        lines.append(f"{label}: {_tally_value(value, field.get('options'))}")
    return "\n".join(lines)


def _tally_value(value: object, options: object) -> str:
    if isinstance(value, list) and isinstance(options, list):
        texts = _by_id(options, "text")
        return ", ".join(as_text(texts.get(_id(chosen), chosen)) for chosen in value)
    if isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
        return ", ".join(_file(item) for item in value)
    return _plain(value)


def _file(upload: dict[str, object]) -> str:
    """An uploaded file or a signature: its name and link."""
    name, url = as_text(upload.get("name")), as_text(upload.get("url"))
    return f"{name} ({url})" if name and url else name or url


def _plain(value: object) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return as_text(value)


def _by_id(items: object, name: str) -> dict[str | int | None, object]:
    """Each object's `name` by its id. Only text and number ids are kept:
    a payload is untrusted, and an object or list id cannot be a key
    (review of #223: it raised TypeError, a 500 on /hooks/)."""
    found: dict[str | int | None, object] = {}
    for item in _objects(items):
        key = _id(item.get("id"))
        if key is not None:
            found[key] = item.get(name)
    return found


def _id(value: object) -> str | int | None:
    if isinstance(value, bool) or not isinstance(value, str | int):
        return None
    return value


def _objects(value: object) -> list[dict[str, object]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []

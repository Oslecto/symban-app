"""How the tools send and take a board's card fields (K257)."""

from apps.boards.domain.card_fields import MAX_FIELDS, FieldInput, FieldSpec, FieldType
from apps.mcp.tools.base import JSONObject
from apps.mcp.tools.ports import TaskRecord
from apps.tasks.usecases import list_task_fields

FIELDS_PROPERTY: JSONObject = {
    "type": "array",
    "maxItems": MAX_FIELDS,
    "description": "Every card field, in order (key: from name). Left out: archived.",
    "items": {
        "type": "object",
        "properties": {
            "key": {"type": "string"},
            "name": {"type": "string"},
            "type": {"enum": [type.value for type in FieldType]},
            "options": {"type": "array", "items": {"type": "string"}},
            "on_card": {"type": "boolean"},
        },
        "required": ["name", "type"],
        "additionalProperties": False,
    },
}


# A card's values (K257.2): the domain checks each key and value against the
# board's fields, so the schema only says it is an object.
VALUES_PROPERTY: JSONObject = {
    "type": "object",
    "description": "Card field values by key (get_board fields); null clears.",
}


def task_fields(workspace_id: int, task: TaskRecord) -> JSONObject:
    """The card field values of a task the tool just wrote (K257.2)."""
    return dict(list_task_fields.for_task(workspace_id, task.id))


def field_inputs(fields: list[JSONObject]) -> list[FieldInput]:
    return [
        FieldInput(
            name=field["name"],
            type=field["type"],
            key=field.get("key"),
            options=tuple(field.get("options", ())),
            on_card=field.get("on_card", False),
        )
        for field in fields
    ]


def field_json(field: FieldSpec) -> JSONObject:
    """A field, leaving out what it does not have (no options, off the card)."""
    result: JSONObject = {"key": field.key, "name": field.name, "type": field.type.value}
    if field.options:
        result["options"] = list(field.options)
    if field.on_card:
        result["on_card"] = True
    return result

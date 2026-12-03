"""Writing a card's field values (K257.2), shared by update_task and
create_task inside their transaction, with the task's row lock held."""

from collections.abc import Mapping

from apps.agents.domain.actors import Actor
from apps.boards.domain.card_fields import FieldSpec, FieldType
from apps.boards.gateways import board_field_gateway
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import publish_task_event
from apps.tasks.domain.activity import ActivityKind, Payload
from apps.tasks.domain.field_values import field_changes
from apps.tasks.gateways import activity_gateway, field_value_gateway
from apps.tasks.usecases._timeline import activity_entry


def _payload(field: FieldSpec, value: str | None) -> Payload:
    # A long text may be 5,000 characters: like the description, only its
    # name is kept.
    payload: Payload = {
        "fields": ["card_field"],
        "card_field": {"key": field.key, "name": field.name, "type": field.type.value},
        "cleared": value is None,
    }
    if value is not None and field.type is not FieldType.LONG_TEXT:
        payload["value"] = value
    return payload


def apply(board_id: int, task_id: int, values: Mapping[str, object], actor: Actor) -> bool:
    """Make `values` (by key) the task's values for those fields (mirror
    state): each value that changes is written, with its own "edited"
    timeline entry and `task.edited` event; one that is already so writes
    nothing. Answers whether anything changed.

    Raises InvalidFieldValue, before any write, for a key the board does
    not have or has archived, or a value its field does not take."""
    stored = board_field_gateway.list_stored(board_id)
    changes = field_changes(
        [field.spec for field in stored if not field.archived],
        {field.spec.key for field in stored if field.archived},
        field_value_gateway.current_values(task_id),
        values,
    )
    ids = {field.spec.key: field.id for field in stored}
    for field, value in changes:
        if value is None:
            field_value_gateway.clear_value(task_id, ids[field.key])
        else:
            field_value_gateway.set_value(task_id, ids[field.key], value)
        edited = activity_gateway.record(
            task_id, ActivityKind.EDITED, actor, payload=_payload(field, value)
        )
        entry = activity_entry(edited)
        publish_task_event.execute(actor, DispatchEvent.TASK_EDITED, task_id, activity=entry)
    return bool(changes)

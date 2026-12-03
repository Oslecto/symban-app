"""A task's card field values (K257.2): the TaskFieldValue rows."""

from collections import defaultdict
from collections.abc import Sequence

from apps.boards.domain.card_fields import FieldSpec, FieldType
from apps.boards.models import BoardField
from apps.tasks.models import TaskFieldValue


def current_values(task_id: int) -> dict[str, str]:
    """The task's stored values by field key, archived fields included."""
    rows = TaskFieldValue.objects.filter(task_id=task_id).values_list("field__key", "value")
    return dict(rows)


def set_value(task_id: int, field_id: int, value: str) -> None:
    """Upsert the one value; the caller holds the task's row lock."""
    TaskFieldValue.objects.update_or_create(
        task_id=task_id, field_id=field_id, defaults={"value": value}
    )


def clear_value(task_id: int, field_id: int) -> None:
    TaskFieldValue.objects.filter(task_id=task_id, field_id=field_id).delete()


def active_values(board_id: int, *, task_id: int | None = None) -> list[TaskFieldValue]:
    """The values of the board's active fields, by task, in field order,
    with their field loaded; only `task_id`'s when given. One query."""
    rows = TaskFieldValue.objects.filter(
        task__board_id=board_id, field__archived_at__isnull=True
    ).select_related("field")
    if task_id is not None:
        rows = rows.filter(task_id=task_id)
    return list(rows.order_by("task_id", "field__position"))


def card_face_values(
    board_id: int, *, task_id: int | None = None
) -> dict[int, list[tuple[FieldSpec, str]]]:
    """What the board cards show (K257.4): each task's values of the
    board's active "on card" fields, in field order, with their field;
    only `task_id`'s when given. One query for the board."""
    rows = TaskFieldValue.objects.filter(
        task__board_id=board_id, field__archived_at__isnull=True, field__on_card=True
    ).select_related("field")
    if task_id is not None:
        rows = rows.filter(task_id=task_id)
    values: dict[int, list[tuple[FieldSpec, str]]] = defaultdict(list)
    for row in rows.order_by("task_id", "field__position"):
        values[row.task_id].append((_spec(row.field), row.value))
    return dict(values)


def _spec(field: BoardField) -> FieldSpec:
    return FieldSpec(
        key=field.key,
        name=field.name,
        type=FieldType(field.type),
        options=tuple(field.options),
        on_card=field.on_card,
    )


def values_by_task(board_id: int, keys: Sequence[str]) -> dict[int, dict[str, str]]:
    """The board's stored values of the active fields `keys`, by task id
    then key (K276's filter); a task with none of them is left out,
    archived tasks included. One query."""
    rows = TaskFieldValue.objects.filter(
        task__board_id=board_id, field__archived_at__isnull=True, field__key__in=list(keys)
    ).values_list("task_id", "field__key", "value")
    values: dict[int, dict[str, str]] = defaultdict(dict)
    for task_id, key, value in rows:
        values[task_id][key] = value
    return dict(values)

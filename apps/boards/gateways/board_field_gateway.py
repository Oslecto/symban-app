from django.db.models import F
from django.utils import timezone

from apps.boards.domain.card_fields import FieldSpec, FieldType, KnownField, StoredField
from apps.boards.models import BoardField


def list_fields(board_id: int) -> tuple[FieldSpec, ...]:
    """The board's active card fields, in order (K257)."""
    rows = BoardField.objects.filter(board_id=board_id, archived_at__isnull=True)
    return tuple(_spec(row) for row in rows.order_by("position"))


def list_stored(board_id: int) -> tuple[StoredField, ...]:
    """Every field the board has, archived ones included: the active ones
    in order, then the archived ones (K257.2)."""
    rows = BoardField.objects.filter(board_id=board_id).order_by(
        F("archived_at").asc(nulls_first=True), "position", "pk"
    )
    return tuple(
        StoredField(id=row.pk, spec=_spec(row), archived=row.archived_at is not None)
        for row in rows
    )


def known_fields(board_id: int) -> dict[str, KnownField]:
    """Every key the board has, archived fields included, with its type."""
    rows = BoardField.objects.filter(board_id=board_id).values_list("key", "type", "archived_at")
    return {
        key: KnownField(FieldType(type), archived=archived_at is not None)
        for key, type, archived_at in rows
    }


def drop_archived_fields(board_id: int, keys: frozenset[str]) -> None:
    """Delete the board's archived fields of `keys` and, by cascade, the
    cards' values for them (K444): a field brought back as another type
    starts empty. Active fields are never deleted."""
    BoardField.objects.filter(board_id=board_id, key__in=keys, archived_at__isnull=False).delete()


def replace_fields(board_id: int, fields: tuple[FieldSpec, ...]) -> None:
    """Make `fields` the board's active list, in order: a known key is
    updated (and restored when archived), a new one inserted, and the
    active fields left out are archived with their values. The caller
    holds the board's row lock, so two replaces do not interleave."""
    for position, field in enumerate(fields):
        BoardField.objects.update_or_create(
            board_id=board_id,
            key=field.key,
            defaults={
                "name": field.name,
                "type": field.type.value,
                "options": list(field.options),
                "position": position,
                "on_card": field.on_card,
                "archived_at": None,
            },
        )
    BoardField.objects.filter(board_id=board_id, archived_at__isnull=True).exclude(
        key__in=[field.key for field in fields]
    ).update(archived_at=timezone.now())


def _spec(row: BoardField) -> FieldSpec:
    return FieldSpec(
        key=row.key,
        name=row.name,
        type=FieldType(row.type),
        options=tuple(row.options),
        on_card=row.on_card,
    )

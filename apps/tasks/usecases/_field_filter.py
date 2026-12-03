"""K276's card field filter, shared by list_tasks, list_tasks_page and the
board page (list_task_cards.with_labels)."""

from collections.abc import Mapping, Sequence

from apps.boards.domain.card_fields import FieldSpec
from apps.boards.gateways import board_field_gateway
from apps.tasks.domain.field_filter_query import filters_from_query
from apps.tasks.domain.field_filters import (
    FieldFilter,
    TaskIds,
    filters_key,
    matching_task_ids,
    parse_field_filters,
)
from apps.tasks.gateways import field_value_gateway


def _matching(board_id: int, filters: Sequence[FieldFilter]) -> TaskIds:
    values = field_value_gateway.values_by_task(board_id, [f.spec.key for f in filters])
    return matching_task_ids(filters, values)


def task_ids(board_id: int, raw: Mapping[str, object] | None) -> tuple[str, TaskIds | None]:
    """The filter `raw` (by field key) as the canonical key a page cursor
    keeps and the task ids it leaves; ("", None) without one. Two queries,
    whatever the board's size. Raises InvalidFieldFilter."""
    if not raw:
        return "", None
    stored = board_field_gateway.list_stored(board_id)
    filters = parse_field_filters(
        [field.spec for field in stored if not field.archived],
        {field.spec.key for field in stored if field.archived},
        raw,
    )
    return filters_key(filters), _matching(board_id, filters)


def from_query(
    board_id: int, query: Mapping[str, Sequence[str]]
) -> tuple[tuple[FieldSpec, ...], tuple[FieldFilter, ...], TaskIds | None]:
    """The board's active fields, the filters its URL `query` asks for
    (what it cannot use dropped) and the task ids they leave, None without
    a filter. One query, two with a filter, whatever the board's size."""
    stored = board_field_gateway.list_stored(board_id)
    active = tuple(field.spec for field in stored if not field.archived)
    filters = filters_from_query(active, query)
    return active, filters, _matching(board_id, filters) if filters else None

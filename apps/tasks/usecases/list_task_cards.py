from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from django.utils import timezone

from apps.boards.domain.card_fields import FieldSpec
from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.gateways import board_gateway, column_gateway
from apps.tasks.domain.cards import CardAssignee, TaskCard, with_activity
from apps.tasks.domain.field_chips import card_chips
from apps.tasks.domain.field_filters import FieldFilter, TaskIds
from apps.tasks.domain.pages import (
    DEFAULT_PAGE_SIZE,
    PageQuery,
    TaskPage,
    decode_cursor,
    next_cursor,
)
from apps.tasks.domain.search import matches_search
from apps.tasks.domain.tags import TagData, TagSummary
from apps.tasks.gateways import (
    approval_gateway,
    assignee_gateway,
    attachment_gateway,
    field_value_gateway,
    tag_gateway,
    task_gateway,
)
from apps.tasks.usecases import _field_filter
from apps.tasks.usecases._assignees import card_assignee
from apps.tasks.usecases._dependencies import board_dependencies
from apps.tasks.usecases._subtasks import board_subtasks, last_column
from apps.tasks.usecases._unanswered import card_unanswered
from apps.tasks.usecases._waiting import recipients, waiting_request
from core.user_action import user_action


@user_action("get_board")
def execute(workspace_id: int, board_id: int) -> list[TaskCard]:
    """What the board shows for each task: title, assignees with each
    agent's own status, the open approval request, the parent or the
    subtasks (K54, archived subtasks included), its labels (K158), what
    it depends on (K212.3), its card field chips (K257.4), its last
    activity and whether its working agent looks stuck (K70) or the card
    waits for an agent's reply (K346), in board order.
    Raises BoardNotFound for a board outside the workspace. Read-only, so it
    takes no actor.

    The board view's read model; the MCP list_tasks/get_task tools return the
    same assignees through their own use cases.
    """
    board_gateway.get_board(workspace_id, board_id)
    assignees: dict[int, list[CardAssignee]] = defaultdict(list)
    for row in assignee_gateway.list_for_board(board_id):
        assignees[row.task_id].append(card_assignee(row))
    requests = approval_gateway.open_for_board(board_id)
    to = recipients(workspace_id, requests)
    waiting = {r.task_id: waiting_request(r, to=to.get(r.pk)) for r in requests}
    done_column = last_column(board_id)
    subtasks = board_subtasks(board_id, waiting.keys(), done_column.pk)
    attachment_counts = attachment_gateway.count_for_board(board_id)
    tags = tag_gateway.tags_by_task(board_id)
    dependencies = board_dependencies(board_id, done_column.pk)
    field_values = field_value_gateway.card_face_values(board_id)
    now = timezone.now()
    # The local day (settings.TIME_ZONE) a date chip counts from.
    today = timezone.localdate(now)
    cards = []
    for t, last_activity_at, actor, kind in task_gateway.list_board_cards(board_id):
        card_assignees, idle = with_activity(tuple(assignees[t.pk]), last_activity_at, now)
        done = t.column_id == done_column.pk
        cards.append(
            TaskCard(
                id=t.pk,
                key=t.key,
                column_id=t.column_id,
                title=t.title,
                assignees=card_assignees,
                waiting=waiting.get(t.pk),
                parent_id=t.parent_id,
                subtasks=tuple(subtasks[t.pk]),
                parent_title="" if t.parent is None else t.parent.title,
                parent_key="" if t.parent is None else t.parent.key,
                parent_on_board=t.parent is not None and t.parent.archived_at is None,
                done=done,
                done_column_id=done_column.pk,
                done_column_name=done_column.name,
                last_activity_at=last_activity_at,
                idle=idle,
                attachment_count=attachment_counts.get(t.pk, 0),
                tags=tuple(
                    TagData(id=tag.id, name=tag.name, color=tag.color) for tag in tags.get(t.pk, ())
                ),
                depends_on=dependencies.get(t.pk, ()),
                chips=card_chips(field_values.get(t.pk, ()), today),
                unanswered=card_unanswered(
                    t.pk,
                    card_assignees,
                    (last_activity_at, actor, kind),
                    done=done,
                    has_request=t.pk in waiting,
                    stalled=idle is not None,
                    now=now,
                ),
            )
        )
    return cards


@dataclass(frozen=True)
class BoardCards:
    """The board page's cards, plus every label of the board in creation
    order, its active card fields in order, the field filters its URL asks
    for and the tasks they leave (None without one, K276.2)."""

    cards: list[TaskCard]
    labels: tuple[TagSummary, ...]
    fields: tuple[FieldSpec, ...] = ()
    field_filters: tuple[FieldFilter, ...] = ()
    field_match: TaskIds | None = None


def with_labels(
    workspace_id: int, board_id: int, field_query: Mapping[str, Sequence[str]] | None = None
) -> BoardCards:
    """`execute`'s cards, plus the board's labels in one extra query, its
    fields in another and, with a field filter in `field_query` (the
    page's URL parameters), the values it reads in a third.

    A label on no card is still listed, so Filter can offer it. The cards'
    tags stay the query `execute` already makes. The page applies the same
    OR rule as `list_tasks(tag_ids)` to those tags in memory, so the
    unfiltered totals ("5 of 8", "1 of 3") do not read the tasks again.
    The field filter is list_tasks' own rule (K276), as task ids the page
    keeps; what the URL asks that the board cannot do is dropped.
    """
    cards = execute(workspace_id, board_id)
    fields, filters, match = _field_filter.from_query(board_id, field_query or {})
    return BoardCards(
        cards=cards,
        labels=tuple(tag_gateway.list_for_board(board_id)),
        fields=fields,
        field_filters=filters,
        field_match=match,
    )


def page(
    workspace_id: int,
    board_id: int,
    column_id: int | None = None,
    *,
    compact: bool = False,
    limit: int | None = None,
    cursor: str | None = None,
    q: str = "",
) -> TaskPage[TaskCard]:
    """`execute`'s cards for the MCP get_board (K203.5): of one column with
    `column_id`, and one page by task id like list_tasks (K69) when `limit`
    or `cursor` is given (DEFAULT_PAGE_SIZE with a cursor alone). A page
    keeps board order, so its cards sit in their columns; `compact` only
    binds the cursor, the tool leaves the fields out. `q` keeps the cards
    the board's search box finds (K443, matches_search). Without limit and
    cursor, every card and no next cursor. Read-only, so it takes no actor.

    Raises BoardNotFound for a board outside the workspace, ColumnNotFound
    for a column not on that board, InvalidCursor for a malformed cursor or
    one of another board, column or compact.
    """
    cards = execute(workspace_id, board_id)
    if column_id is not None:
        if column_id not in {column.id for column in column_gateway.list_columns(board_id)}:
            raise ColumnNotFound()
        cards = [card for card in cards if card.column_id == column_id]
    cards = [card for card in cards if matches_search(q, card.key, card.title)]
    if limit is None and cursor is None:
        return TaskPage(cards, None)
    query = PageQuery(board_id, column_id, include_archived=False, compact=compact)
    after_id = 0 if cursor is None else decode_cursor(cursor, query)
    size = DEFAULT_PAGE_SIZE if limit is None else limit
    ids = sorted(card.id for card in cards if card.id > after_id)[: size + 1]
    kept = set(ids[:size])
    return TaskPage([card for card in cards if card.id in kept], next_cursor(ids, size, query))

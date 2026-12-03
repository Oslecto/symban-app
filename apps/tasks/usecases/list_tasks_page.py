from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from django.utils import timezone

from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.gateways import board_gateway, column_gateway
from apps.tasks.domain.filters import NO_FILTER, TaskFilter
from apps.tasks.domain.pages import (
    DEFAULT_PAGE_SIZE,
    PageQuery,
    TaskPage,
    decode_cursor,
    next_cursor,
)
from apps.tasks.domain.stalled import STALLED_AFTER
from apps.tasks.domain.tags import canonical_tag_ids
from apps.tasks.gateways import tag_gateway, task_gateway
from apps.tasks.usecases import _field_filter
from apps.tasks.usecases._task_filter import check_task_filter

if TYPE_CHECKING:
    from apps.tasks.models import Task


def execute(
    workspace_id: int,
    board_id: int,
    column_id: int | None = None,
    *,
    include_archived: bool = False,
    top_level_only: bool = False,
    compact: bool = False,
    limit: int | None = None,
    cursor: str | None = None,
    tag_ids: Sequence[int] | None = None,
    task_filter: TaskFilter = NO_FILTER,
    field_filter: Mapping[str, object] | None = None,
) -> TaskPage["Task"]:
    """One page of the tasks `list_tasks` reads (K69), by task id, so a task
    moved while an agent pages through the board is read exactly once.
    `limit` tasks per page (DEFAULT_PAGE_SIZE when only a cursor is given),
    starting after `cursor`, the previous page's `next_cursor`. `compact`
    tasks leave their description unread. `top_level_only` keeps the tasks
    without a parent (K82); the query filters them, so a page stays full.
    `task_filter` narrows the query too (K176), and so does `field_filter`
    (K276), which the cursor remembers. Read-only, so it takes no actor.

    Only the MCP `list_tasks` tool pages; the board reads every task with
    list_tasks, which stays the tool's user action.

    Raises BoardNotFound for a board outside the workspace, ColumnNotFound
    for a column not on that board, InvalidCursor for a malformed cursor or
    one of another board or filter, AgentNotOnBoard for a filter's agent
    not on the board, PersonNotInWorkspace for its person not in the
    workspace, InvalidFieldFilter for a bad field filter.
    """
    board_gateway.get_board(workspace_id, board_id)
    if column_id is not None and column_id not in {
        column.id for column in column_gateway.list_columns(board_id)
    }:
        raise ColumnNotFound()
    ids = canonical_tag_ids(tag_ids)
    if ids:
        tag_gateway.require_on_board(board_id, ids)
    check_task_filter(workspace_id, board_id, task_filter)
    key, task_ids = _field_filter.task_ids(board_id, field_filter)
    query = PageQuery(
        board_id, column_id, include_archived, compact, top_level_only, ids, task_filter, key
    )
    after_id = 0 if cursor is None else decode_cursor(cursor, query)
    size = DEFAULT_PAGE_SIZE if limit is None else limit
    rows = task_gateway.list_tasks_after(
        board_id,
        column_id,
        include_archived,
        after_id,
        size + 1,
        compact=compact,
        top_level_only=top_level_only,
        tag_ids=ids,
        task_filter=task_filter,
        stalled_before=timezone.now() - STALLED_AFTER,
        task_ids=task_ids,
    )
    return TaskPage(rows[:size], next_cursor([row.id for row in rows], size, query))

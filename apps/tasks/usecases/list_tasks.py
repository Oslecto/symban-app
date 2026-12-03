from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from django.utils import timezone

from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.gateways import board_gateway, column_gateway
from apps.tasks.domain.filters import NO_FILTER, TaskFilter
from apps.tasks.domain.stalled import STALLED_AFTER
from apps.tasks.domain.subtasks import is_top_level
from apps.tasks.domain.tags import canonical_tag_ids
from apps.tasks.gateways import tag_gateway, task_gateway
from apps.tasks.usecases import _field_filter
from apps.tasks.usecases._task_filter import check_task_filter
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.tasks.models import Task


@user_action("list_tasks")
def execute(
    workspace_id: int,
    board_id: int,
    column_id: int | None = None,
    *,
    include_archived: bool = False,
    top_level_only: bool = False,
    tag_ids: Sequence[int] | None = None,
    task_filter: TaskFilter = NO_FILTER,
    field_filter: Mapping[str, object] | None = None,
) -> list["Task"]:
    """The tasks of one board of the caller's workspace, by column position
    then task position; only those of `column_id` when it is given.
    Archived tasks (#20) only with `include_archived`, after each column's
    others. With `top_level_only`, only the tasks without a parent (K82):
    the features and the standalone tasks. Raises
    BoardNotFound for a board outside the workspace, ColumnNotFound for a
    column that is not on that board. `tag_ids` keeps tasks carrying any of
    those tags (OR). An id from another board, or a missing one, raises
    TagNotOnBoard. `task_filter` keeps the tasks it describes (K176); an
    agent not on the board raises AgentNotOnBoard, a person not in the
    workspace PersonNotInWorkspace (K203.4). `field_filter` keeps the
    tasks whose card field values pass it (K276), by field key; a bad one
    raises InvalidFieldFilter. Read-only, so it takes no actor.

    Shared by the board view and the MCP `list_tasks` tool (#14).
    """
    board_gateway.get_board(workspace_id, board_id)
    ids = canonical_tag_ids(tag_ids)
    if ids:
        tag_gateway.require_on_board(board_id, ids)
    check_task_filter(workspace_id, board_id, task_filter)
    _, task_ids = _field_filter.task_ids(board_id, field_filter)
    stalled_before = timezone.now() - STALLED_AFTER
    if column_id is None:
        tasks = task_gateway.list_tasks(
            board_id,
            include_archived,
            tag_ids=ids,
            task_filter=task_filter,
            stalled_before=stalled_before,
            task_ids=task_ids,
        )
    elif column_id in {column.id for column in column_gateway.list_columns(board_id)}:
        tasks = task_gateway.list_column_tasks(
            column_id,
            include_archived,
            tag_ids=ids,
            task_filter=task_filter,
            stalled_before=stalled_before,
            task_ids=task_ids,
        )
    else:
        raise ColumnNotFound()
    return [t for t in tasks if is_top_level(t.parent_id)] if top_level_only else tasks

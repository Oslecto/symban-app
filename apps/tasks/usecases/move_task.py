from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.usecases import check_acting_board
from apps.analytics.domain.card_writes import CardAction
from apps.analytics.usecases import record_card_written
from apps.boards.domain.column_names import ColumnChoice, ColumnName, match_column
from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.gateways import board_gateway, column_gateway
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import publish_task_event, trigger_agents
from apps.tasks.domain.activity import ActivityKind, named
from apps.tasks.domain.dependencies import check_move_right
from apps.tasks.domain.exceptions import TaskArchived, TaskNotFound
from apps.tasks.domain.positions import target_position
from apps.tasks.gateways import activity_gateway, assignee_gateway, task_gateway
from apps.tasks.usecases._dependencies import task_dependencies
from apps.tasks.usecases._live import task_changed
from apps.tasks.usecases._timeline import activity_entry
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.tasks.models import Task


@user_action("move_tasks")
def execute(
    workspace_id: int,
    task_id: int,
    column: int | ColumnName,
    position: int | None = None,
    *,
    actor: Actor,
) -> "Task":
    """Move a task of the caller's workspace to a column of its own board,
    at `position` (0 is the top) or at the bottom when None. A position past
    the end is the bottom. Positions in both columns stay contiguous.

    Mirror state (CLAUDE.md, "Idempotency"): the call names where the task
    ends, so a replay lands it in the same place. Every column of the board
    is locked first, so concurrent moves and creates on it do not clash.
    A task entering a trigger column (#27) dispatches
    `task.entered_trigger_column` to its assigned agents, the actor
    excepted. Only entering counts: a replay or a reorder inside that
    column dispatches nothing. Entering is also what the "moved" timeline
    entry records (#9); a reorder inside a column is not history. Entering
    any other column is published as `task.moved` to the workspace webhook
    only (K31.5.2).

    Shared by the board's drag and drop and, task by task, the MCP
    `move_tasks` tool (#16, K203.1).
    The board sends a column id; an agent may send the column's name
    instead (K71), looked up on the task's board on every call, so a replay
    still lands in the same place.

    Raises TaskNotFound (also for a task of another workspace),
    TaskArchived for an archived task (#20: restore it first),
    ColumnNotFound for a column that is not on the task's board,
    ColumnNameNotFound or ColumnNameAmbiguous for a name,
    InvalidTaskPosition for a negative position, or TaskBlocked for a move
    right while a dependency is not in the board's last column (K212.2):
    left and within its column stay free.
    """
    with transaction.atomic():
        board_id = task_gateway.find_board_id(workspace_id, task_id)
        if board_id is None:
            raise TaskNotFound()
        check_acting_board.execute(actor, board_id)
        columns = {column.id: column for column in column_gateway.lock_board_columns(board_id)}
        if isinstance(column, ColumnName):
            board = board_gateway.get_board(workspace_id, board_id)
            choices = [ColumnChoice(c.id, c.name, c.position) for c in columns.values()]
            column_id = match_column(column, board.name, choices)
        else:
            column_id = column
        if column_id not in columns:
            raise ColumnNotFound()
        current = task_gateway.get_task(task_id)
        if current.archived_at is not None:
            raise TaskArchived()
        source = columns[current.column_id]
        target = columns[column_id]
        if target.position > source.position:
            done = max(columns.values(), key=lambda c: c.position)
            check_move_right(current.key, task_dependencies(current), done.name)
        size = task_gateway.count_other_tasks(column_id, task_id)
        task = task_gateway.place_task(task_id, column_id, target_position(position, size))
        if (task.column_id, task.position) != (current.column_id, current.position):
            task_changed(task_id)
        if source.id == target.id:
            return task
        moved = activity_gateway.record(
            task_id,
            ActivityKind.MOVED,
            actor,
            payload={
                "from_column": named(source.id, source.name),
                "to_column": named(target.id, target.name),
            },
        )
        record_card_written.execute(workspace_id, board_id, task_id, CardAction.MOVE, actor)
        if target.is_trigger:
            trigger_agents.execute(
                actor,
                DispatchEvent.TASK_ENTERED_TRIGGER_COLUMN,
                task_id,
                assignee_gateway.agent_ids(task_id),
                activity=activity_entry(moved),
            )
        else:
            publish_task_event.execute(
                actor, DispatchEvent.TASK_MOVED, task_id, activity=activity_entry(moved)
            )
        return task

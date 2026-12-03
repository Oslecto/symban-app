from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.boards.domain.column_edits import check_removal
from apps.boards.domain.entities import RemovedColumn
from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.gateways import column_gateway, live_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change
from apps.integrations.gateways import integration_gateway
from apps.tasks.domain.activity import ActivityKind, named
from apps.tasks.gateways import activity_gateway, task_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.events import AgentEvent
    from apps.boards.models import Column


def _result(removed: RemovedColumn) -> dict[str, object]:
    return {
        "column_id": removed.column_id,
        "target_column_id": removed.target_column_id,
        "moved_task_ids": list(removed.moved_task_ids),
    }


def _replayed(event: "AgentEvent") -> RemovedColumn:
    stored = event_gateway.get_result(event)
    return RemovedColumn(
        stored["column_id"], stored["target_column_id"], tuple(stored["moved_task_ids"])
    )


def _move_tasks(column: "Column", target: "Column", actor: Actor) -> tuple[int, ...]:
    moved = task_gateway.append_column_tasks(column.id, target.id)
    payload = {
        "from_column": named(column.id, column.name),
        "to_column": named(target.id, target.name),
    }
    for task_id in moved:
        activity_gateway.record(task_id, ActivityKind.MOVED, actor, payload=payload)
    return tuple(moved)


@user_action("remove_column")
def execute(
    workspace_id: int,
    column_id: int,
    target_column_id: int | None = None,
    event: "AgentEvent | None" = None,
    *,
    actor: Actor,
) -> RemovedColumn:
    """Remove a column of a board of the caller's workspace (#13). Tasks
    are never deleted with it: a column that holds any needs
    `target_column_id`, another column of the same board, and they move to
    its bottom in their order, each with a "moved" timeline entry by `actor`
    (that is why this column change takes an actor; the column itself gets
    no audit entry, #100). A board keeps at least one column; the positions
    right of the removed one close up.

    Moving tasks out of a removed column is housekeeping, not a task
    entering a column: it wakes no agent even when the target is a trigger
    column (#27), and publishes no `task.moved`; the one `column.removed`
    event to the workspace webhook (K31.5.2) lists the moved tasks.

    `event` is set by the MCP `remove_column` tool: recorded before the
    change, in the same transaction; a replay answers with the first result
    and changes nothing (CLAUDE.md, "Idempotency"). The UI passes no event.

    Integrations whose destination is the column (K134) need the target
    too, and are pointed at it.

    Raises ColumnNotFound (the column, or a target that is not on its
    board; also another workspace's), BoardNeedsAColumn, InvalidTargetColumn,
    ColumnHasTasks or ColumnHasIntegrations.
    """
    with transaction.atomic():
        # Claimed first: on a replay the column is already gone.
        if event is not None and not event_gateway.claim(event, "remove_column"):
            return _replayed(event)
        # Lock the whole board (as moves do) before trusting the column: one
        # removed meanwhile is missing from the locked set, like an unknown one.
        found = column_gateway.find_column(workspace_id, column_id)
        locked = column_gateway.lock_board_columns(found.board_id) if found else []
        columns = {c.id: c for c in locked}
        if column_id not in columns:
            raise ColumnNotFound()
        check_acting_board.execute(actor, columns[column_id].board_id)
        check_removal(
            column_id,
            list(columns),
            task_count=task_gateway.count_column_tasks(column_id),
            integration_count=integration_gateway.count_column_integrations(column_id),
            target_id=target_column_id,
        )
        column = columns[column_id]
        moved: tuple[int, ...] = ()
        if target_column_id is not None:
            moved = _move_tasks(column, columns[target_column_id], actor)
            integration_gateway.move_column_integrations(column_id, target_column_id)
        column_gateway.delete_column(column_id)
        column_gateway.close_gap(column.board_id, column.position)
        removed = RemovedColumn(column_id, target_column_id, moved)
        live_gateway.workspace_changed(workspace_id)
        publish_change.execute(
            actor,
            DispatchEvent.COLUMN_REMOVED,
            workspace_id,
            Subject(kind=SubjectKind.COLUMN, id=column_id, name=column.name),
            revision=column.revision,
            details={"target_column_id": target_column_id, "moved_task_ids": list(moved)},
            board_id=column.board_id,
            hint=McpHint(tool="get_board", arguments={"board_id": column.board_id}),
        )
        if event is not None:
            event_gateway.save_result(event, _result(removed))
        return removed

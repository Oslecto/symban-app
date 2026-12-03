from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.usecases import check_acting_board
from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.gateways import column_gateway, live_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.boards.models import Column


@user_action("set_column_trigger")
def execute(
    workspace_id: int, column_id: int, *, is_trigger: bool, actor: Actor | None = None
) -> "Column":
    """Mark or unmark a column as a trigger column (#27): a task entering it
    wakes the task's assigned agents (move_task). Mirror state: the call
    names the final value, so a replay changes nothing and publishes
    nothing; a new value is published as `column.trigger_changed` to the
    workspace webhook (K31.5.2). It changes no task, so it writes no
    timeline entry; an audit entry is #100, like the other column changes.
    `actor` (a person from the UI, the calling agent over MCP) is who the
    workspace webhook event names; None publishes it with a null actor.

    Shared by the board's column header toggle and the MCP
    `set_column_trigger` tool.

    Raises ColumnNotFound (also for a column of another workspace).
    """
    with transaction.atomic():
        column = column_gateway.lock_column(workspace_id, column_id)
        if column is None:
            raise ColumnNotFound()
        check_acting_board.execute(actor, column.board_id)
        if column.is_trigger != is_trigger:
            column_gateway.set_trigger(column_id, is_trigger)
            live_gateway.workspace_changed(workspace_id)
            publish_change.execute(
                actor,
                DispatchEvent.COLUMN_TRIGGER_CHANGED,
                workspace_id,
                Subject(kind=SubjectKind.COLUMN, id=column_id, name=column.name),
                revision=column_gateway.bump_revision(column_id),
                details={"is_trigger": is_trigger},
                board_id=column.board_id,
                hint=McpHint(tool="get_board", arguments={"board_id": column.board_id}),
            )
        return column_gateway.get_column(column_id)

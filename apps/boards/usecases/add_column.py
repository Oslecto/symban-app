from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.boards.domain.column_edits import normalize_column_name
from apps.boards.gateways import board_gateway, column_gateway, live_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.events import AgentEvent
    from apps.boards.models import Column


@user_action("add_column")
def execute(
    workspace_id: int,
    board_id: int,
    name: str,
    event: "AgentEvent | None" = None,
    *,
    actor: Actor | None = None,
) -> "Column":
    """Add a column at the right end of a board of the caller's workspace
    (#13). The board's columns are locked first, so two adds queue up; the
    position is read after the lock, in a new statement, so the add that
    waited sees the column the other one inserted (SYMBAN-B).

    `event` is set by the MCP `add_column` tool: recorded before the column,
    in the same transaction; a replay answers with the column the first call
    added (CLAUDE.md, "Idempotency"). The UI passes no event. It changes no
    task, so it takes no actor and writes no timeline entry; an audit entry
    for board changes is undecided (#100). The new column is published as
    `column.added` to the workspace webhook (K31.5.2).
    `actor` (a person from the UI, the calling agent over MCP) is who the
    workspace webhook event names; None publishes it with a null actor.

    Raises InvalidColumnName or BoardNotFound (also another workspace's).
    """
    normalized = normalize_column_name(name)
    with transaction.atomic():
        board_gateway.get_board(workspace_id, board_id)
        if event is not None and not event_gateway.claim(event, "add_column"):
            return column_gateway.get_column(event_gateway.get_result(event)["column_id"])
        check_acting_board.execute(actor, board_id)
        column_gateway.lock_board_columns(board_id)
        position = column_gateway.next_position(board_id)
        column = column_gateway.create_column(board_id, normalized, position)
        live_gateway.workspace_changed(workspace_id)
        publish_change.execute(
            actor,
            DispatchEvent.COLUMN_ADDED,
            workspace_id,
            Subject(kind=SubjectKind.COLUMN, id=column.id, name=column.name),
            revision=column.revision,
            details={"position": position},
            board_id=board_id,
            hint=McpHint(tool="get_board", arguments={"board_id": board_id}),
        )
        if event is not None:
            event_gateway.save_result(event, {"column_id": column.id})
        return column

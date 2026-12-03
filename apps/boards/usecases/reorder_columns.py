from collections.abc import Sequence
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.usecases import check_acting_board
from apps.boards.domain.column_edits import check_column_order
from apps.boards.gateways import board_gateway, column_gateway, live_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.boards.models import Column


@user_action("reorder_columns")
def execute(
    workspace_id: int, board_id: int, column_ids: Sequence[int], *, actor: Actor | None = None
) -> list["Column"]:
    """Put the columns of a board of the caller's workspace in the order of
    `column_ids`, which names every one of them once (#13). Returns them left
    to right.

    Mirror state: the call names the whole final order, so a replay ends in
    the same order (a "move this one left" delta would not). The board's
    columns are locked first, as moves and adds lock them. No audit entry,
    as the other column changes (#100). A new order is published as
    `board.columns_reordered` to the workspace webhook (K31.5.2); the same
    order again publishes nothing.
    `actor` (a person from the UI, the calling agent over MCP) is who the
    workspace webhook event names; None publishes it with a null actor.

    Shared by the board's column drag and move buttons and the MCP
    `reorder_columns` tool.

    Raises BoardNotFound (also another workspace's) or InvalidColumnOrder.
    """
    with transaction.atomic():
        board = board_gateway.get_board(workspace_id, board_id)
        check_acting_board.execute(actor, board_id)
        locked = column_gateway.lock_board_columns(board_id)
        check_column_order([column.id for column in locked], column_ids)
        before = [column.id for column in sorted(locked, key=lambda c: c.position)]
        column_gateway.set_positions(column_ids)
        if before != list(column_ids):
            live_gateway.workspace_changed(workspace_id)
            publish_change.execute(
                actor,
                DispatchEvent.BOARD_COLUMNS_REORDERED,
                workspace_id,
                Subject(kind=SubjectKind.BOARD, id=board_id, name=board.name),
                revision=board_gateway.bump_revision(board_id),
                details={"column_ids": list(column_ids)},
                board_id=board_id,
                hint=McpHint(tool="get_board", arguments={"board_id": board_id}),
            )
        return column_gateway.list_columns(board_id)

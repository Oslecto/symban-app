from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.usecases import check_acting_board
from apps.boards.domain.column_edits import normalize_column_name
from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.gateways import column_gateway, live_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.boards.models import Column


@user_action("rename_column")
def execute(
    workspace_id: int, column_id: int, name: str, *, actor: Actor | None = None
) -> "Column":
    """Rename a column of a board of the caller's workspace (#13).

    Mirror state: the call names the final name, so a replay ends in the
    same state and publishes nothing; a new name is published as
    `column.renamed` to the workspace webhook (K31.5.2). The timeline entries already written keep the old name (a
    snapshot, apps/tasks/domain/activity.py). No audit entry, as the other
    column changes (#100).
    `actor` (a person from the UI, the calling agent over MCP) is who the
    workspace webhook event names; None publishes it with a null actor.

    Shared by the column header's rename and the MCP `rename_column` tool.

    Raises InvalidColumnName or ColumnNotFound (also another workspace's).
    """
    normalized = normalize_column_name(name)
    with transaction.atomic():
        column = column_gateway.lock_column(workspace_id, column_id)
        if column is None:
            raise ColumnNotFound()
        check_acting_board.execute(actor, column.board_id)
        if column.name != normalized:
            column_gateway.rename_column(column_id, normalized)
            live_gateway.workspace_changed(workspace_id)
            publish_change.execute(
                actor,
                DispatchEvent.COLUMN_RENAMED,
                workspace_id,
                Subject(kind=SubjectKind.COLUMN, id=column_id, name=normalized),
                revision=column_gateway.bump_revision(column_id),
                details={"from": column.name, "to": normalized},
                board_id=column.board_id,
                hint=McpHint(tool="get_board", arguments={"board_id": column.board_id}),
            )
        return column_gateway.get_column(column_id)

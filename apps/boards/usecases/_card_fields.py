"""Writing a board's card fields (K257), shared by set_board_fields (the
settings page) and update_board (the MCP tool, with its event)."""

from apps.agents.domain.actors import Actor
from apps.boards.domain.card_fields import FieldSpec, check_type_changes
from apps.boards.gateways import board_field_gateway, board_gateway, live_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change


def apply(
    workspace_id: int,
    board_id: int,
    board_name: str,
    fields: tuple[FieldSpec, ...],
    actor: Actor | None,
    *,
    drop_old_values: bool,
) -> bool:
    """Make `fields` the board's whole list (mirror state): the same list
    again changes nothing and answers False. Otherwise the open boards get
    the live signal and the workspace webhook `board.fields_changed`; a
    field definition has no timeline entry, as the other board changes
    (#100). The caller holds the board's row lock.

    A removed field sent back with another type comes back empty once
    `drop_old_values` confirms it (K444): its old values are deleted.

    Raises CardFieldTypeChanged for an active key sent with another type,
    RemovedFieldRetyped for a removed one without `drop_old_values`."""
    known = board_field_gateway.known_fields(board_id)
    retyped = check_type_changes(known, fields, drop_old_values=drop_old_values)
    if board_field_gateway.list_fields(board_id) == fields:
        return False
    board_field_gateway.drop_archived_fields(board_id, retyped)
    board_field_gateway.replace_fields(board_id, fields)
    live_gateway.workspace_changed(workspace_id)
    publish_change.execute(
        actor,
        DispatchEvent.BOARD_FIELDS_CHANGED,
        workspace_id,
        Subject(kind=SubjectKind.BOARD, id=board_id, name=board_name),
        revision=board_gateway.bump_revision(board_id),
        details={"fields": [field.key for field in fields]},
        board_id=board_id,
        hint=McpHint(tool="get_board", arguments={"board_id": board_id}),
    )
    return True

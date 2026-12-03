from collections.abc import Sequence

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.usecases import check_acting_board
from apps.boards.domain.card_fields import FieldInput, parse_fields
from apps.boards.domain.entities import BoardFields
from apps.boards.gateways import board_gateway
from apps.boards.usecases import _card_fields
from core.user_action import user_action


@user_action("update_board")
def execute(
    workspace_id: int,
    board_id: int,
    fields: Sequence[FieldInput],
    *,
    drop_old_values: bool = False,
    actor: Actor | None = None,
) -> BoardFields:
    """Set a board's card fields (K257) from Board settings: `fields` is
    the whole list, in order. The MCP `update_board(fields=[...])` writes
    the same way, through update_board and its event.

    `drop_old_values` brings a removed field back as another type, without
    its old values (K444).

    Raises InvalidCardFields, CardFieldTypeChanged, RemovedFieldRetyped,
    BoardNotFound (also
    for another workspace's board), BoardArchived or the acting-board
    errors."""
    specs = parse_fields(fields)
    with transaction.atomic():
        board = board_gateway.lock_board(workspace_id, board_id)
        check_acting_board.execute(actor, board_id)
        changed = _card_fields.apply(
            workspace_id, board_id, board.name, specs, actor, drop_old_values=drop_old_values
        )
    return BoardFields(board_id=board_id, fields=specs, changed=changed)

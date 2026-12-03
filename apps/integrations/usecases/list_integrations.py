from collections.abc import Collection
from typing import TYPE_CHECKING

from apps.boards.gateways import board_gateway
from apps.integrations.gateways import integration_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.integrations.models import Integration


@user_action("list_integrations")
def execute(
    workspace_id: int, board_id: int | None = None, *, within: "Collection[int] | None"
) -> list["Integration"]:
    """The workspace's integrations, by board then name, each with its
    board, column and assignee; one board's with `board_id`. Raises
    BoardNotFound for a board of another workspace. Only the boards
    `within` when given (K395.2: the boards an MCP credential reaches).
    `within` has no default (K395.4): a caller always says which boards it
    may show, None only for every board of the workspace."""
    if board_id is not None:
        board_gateway.get_board(workspace_id, board_id)
    return integration_gateway.list_integrations(workspace_id, board_id, within=within)

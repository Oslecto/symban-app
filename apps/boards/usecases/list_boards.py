from collections.abc import Collection
from typing import TYPE_CHECKING

from apps.boards.gateways import board_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.boards.models import Board


@user_action("list_boards")
def execute(
    workspace_id: int,
    name_contains: str = "",
    *,
    archived: bool = False,
    within: "Collection[int] | None",
) -> list["Board"]:
    """The active boards of one workspace (an archived board is left out,
    K157.5), or only its archived ones with `archived` (K157.6), by name,
    optionally only those whose name contains `name_contains`
    (case-insensitive). Read-only, so it takes no actor.

    Shared by the home view, the board switcher search and the MCP
    `list_boards` tool (#10). With `within`, only those boards (K395.2:
    the boards an MCP credential reaches); None, every board.
    `within` has no default (K395.4): a caller always says which boards it
    may show, None only for every board of the workspace.
    """
    return board_gateway.list_boards(workspace_id, name_contains, archived=archived, within=within)

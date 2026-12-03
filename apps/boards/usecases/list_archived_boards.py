from collections.abc import Collection

from apps.boards.domain.entities import ArchivedBoard
from apps.boards.gateways import board_gateway
from core.user_action import user_action


@user_action("list_boards")
def execute(workspace_id: int, *, within: "Collection[int] | None") -> list[ArchivedBoard]:
    """The workspace's archived boards, newest archived first, with their
    task count and who archived them (K157.6): the "Archived boards" page
    and an archived board's summary. Agents list them with list_boards
    archived: true. Read-only, so it takes no actor.

    Only the boards `within` (K395.4: the boards the person opens); no
    default, so a caller always says which, None for every board."""
    return board_gateway.list_archived_boards(workspace_id, within)

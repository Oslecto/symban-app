"""Archive and restore a board in tests (K157) without the use case's
checks and events (update_board archived, K157.5, has its own tests).
Through the gateway, so tests outside the boards app (MCP) need no gateway
import of their own."""

from apps.boards.gateways import board_gateway
from apps.workspaces.factories import a_person


def archive_board(board_id: int) -> None:
    assert board_gateway.set_archived(board_id, a_person())


def unarchive_board(board_id: int) -> None:
    assert board_gateway.clear_archived(board_id)

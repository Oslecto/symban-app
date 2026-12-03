from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.boards.domain.access import BoardVisibility, check_removable
from apps.boards.gateways import board_access_gateway
from apps.boards.usecases import _access
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, board_id: int, person_id: int, *, actor: Actor) -> bool:
    """Take a person off a board (K395.6), from its Access page. Only its
    creator or a workspace Owner (AccessChangeNotAllowed). The last member
    of a private board stays (LastPrivateMember): only the Owners would
    open it otherwise. Whoever is removed stops opening a private board at
    their next request, page or MCP. Mirror state: someone not on it
    changes nothing and publishes nothing. Returns whether they were
    removed.

    Raises BoardNotFound for a board out of the acting person's reach.
    """
    with transaction.atomic():
        board = _access.lock_managed_board(workspace_id, board_id, actor)
        members = board_access_gateway.member_ids(board_id)
        if person_id not in members:
            return False
        check_removable(BoardVisibility(board.visibility), member_ids=members, person_id=person_id)
        board_access_gateway.remove_member(board_id, person_id)
        _access.publish(workspace_id, board, actor, {"removed": _access.named(person_id)})
        return True

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.boards.domain.exceptions import NotAWorkspacePerson
from apps.boards.gateways import board_access_gateway
from apps.boards.usecases import _access
from apps.workspaces.gateways import membership_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, board_id: int, person_id: int, *, actor: Actor) -> bool:
    """Add a person of the workspace to a board (K395.6), from its Access
    page. Only its creator or a workspace Owner (AccessChangeNotAllowed);
    only a person already in the workspace (NotAWorkspacePerson): bringing
    someone in is the workspace invitation (K141). Mirror state: a member
    already on it changes nothing and publishes nothing. Returns whether
    they were added.

    Raises BoardNotFound for a board out of the acting person's reach.
    """
    with transaction.atomic():
        board = _access.lock_managed_board(workspace_id, board_id, actor)
        if not membership_gateway.is_member(workspace_id, person_id):
            raise NotAWorkspacePerson()
        if not board_access_gateway.add_member(board_id, person_id):
            return False
        _access.publish(workspace_id, board, actor, {"added": _access.named(person_id)})
        return True

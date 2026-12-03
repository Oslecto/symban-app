from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.boards.domain.access import BoardVisibility, team_for
from apps.boards.gateways import board_access_gateway
from apps.boards.usecases import _access
from core.user_action import user_action


@user_action(ui_only=True)
def execute(
    workspace_id: int,
    board_id: int,
    visibility: BoardVisibility,
    *,
    team_id: int | None = None,
    actor: Actor,
) -> bool:
    """Set who opens a board (K395.6, K398.4), from its Access page: the
    whole workspace, a team (`team_id`, TeamRequired without one) or its
    members only, a private board with an optional team whose leaders also
    open it (request 464, default 1). A workspace board drops its team.
    Only its creator, a leader of its team or a workspace Owner
    (AccessChangeNotAllowed); the team is one the person is in, or the
    board's own, or any for an Owner (TeamNotAvailable). Its members stay
    as they are every way, so going back and forth loses nobody.

    A board with no member made private gets the person who did it as its
    member (a board from before K395.6 has none): a private board never
    ends up open to the Owners and leaders only. Mirror state: the
    visibility and team it already has change nothing and publish
    nothing, so a replayed post is harmless. Returns whether it changed.

    Raises BoardNotFound for a board out of the person's reach.
    """
    team_id = team_for(visibility, team_id)
    with transaction.atomic():
        board = _access.lock_managed_board(workspace_id, board_id, actor)
        team = None
        if team_id is not None:
            team = _access.chosen_team(workspace_id, board.team_id, team_id, actor.id)
        if not board_access_gateway.set_access(board_id, visibility, team_id):
            return False
        if visibility is BoardVisibility.PRIVATE and not board_access_gateway.member_ids(board_id):
            board_access_gateway.add_member(board_id, actor.id)
        details = {"visibility": visibility.value, "team": _access.team_named(team)}
        _access.publish(workspace_id, board, actor, details)
        return True

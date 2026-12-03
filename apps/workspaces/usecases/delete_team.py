from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.workspaces.domain.exceptions import TeamHasBoards
from apps.workspaces.gateways import team_gateway
from apps.workspaces.usecases import _teams
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, team_id: int, *, actor: Actor) -> str:
    """Delete a team and its people rows (K398.3); returns its name. Only
    a workspace Owner (OnlyOwnersManageTeams). A team with boards, archived
    ones too, stays (TeamHasBoards names them, request 464 default 7).
    Published as `team.changed` with `deleted`.

    UI-only (ADR-001, Teams). Not repeatable by design: deleting it again
    raises TeamNotFound and changes nothing.
    """
    _teams.check_owner(workspace_id, actor)
    with transaction.atomic():
        team = team_gateway.lock(workspace_id, team_id)
        boards = tuple(team_gateway.board_names(team.pk))
        if boards:
            raise TeamHasBoards(boards)
        team_gateway.delete(team.pk)
        # The row is gone: the deletion is the change after its last one.
        _teams.publish(
            workspace_id, team.pk, team.name, actor, team.revision + 1, {"deleted": True}
        )
        return team.name

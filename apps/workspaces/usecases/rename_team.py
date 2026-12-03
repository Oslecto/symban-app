from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.workspaces.domain.teams import normalize_team_name
from apps.workspaces.gateways import team_gateway
from apps.workspaces.usecases import _teams
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, team_id: int, name: str, *, actor: Actor) -> bool:
    """Rename a team (K398.3); whether the name changed. Only a workspace
    Owner (OnlyOwnersManageTeams). Mirror state: the name it already has
    changes and publishes nothing. Published as `team.changed` with
    `renamed`.

    UI-only (ADR-001, Teams). Raises TeamNotFound, InvalidTeamName or
    TeamNameTaken.
    """
    _teams.check_owner(workspace_id, actor)
    clean = normalize_team_name(name)
    with transaction.atomic():
        team = team_gateway.lock(workspace_id, team_id)
        if team.name == clean:
            return False
        revision = team_gateway.rename(team.pk, clean)
        details = {"renamed": {"from": team.name, "to": clean}}
        _teams.publish(workspace_id, team.pk, clean, actor, revision, details)
        return True

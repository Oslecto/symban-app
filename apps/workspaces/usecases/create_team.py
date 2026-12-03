from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.workspaces.domain.teams import normalize_team_name
from apps.workspaces.gateways import team_gateway
from apps.workspaces.usecases import _teams
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, name: str, *, actor: Actor) -> int:
    """Create a team of the workspace (K398.3) and return its id. Only a
    workspace Owner (OnlyOwnersManageTeams). Published as `team.changed`
    with `created`.

    UI-only (ADR-001, Teams). A repeated submit is refused as
    TeamNameTaken, so it makes one team. Raises InvalidTeamName.
    """
    _teams.check_owner(workspace_id, actor)
    clean = normalize_team_name(name)
    with transaction.atomic():
        team = team_gateway.create(workspace_id, clean)
        _teams.publish(workspace_id, team.pk, team.name, actor, team.revision, {"created": True})
        return team.pk

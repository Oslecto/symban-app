from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.workspaces.domain.exceptions import NotInTeam
from apps.workspaces.gateways import team_gateway
from apps.workspaces.usecases import _teams
from core.user_action import user_action


@user_action(ui_only=True)
def execute(
    workspace_id: int, team_id: int, person_id: int, is_leader: bool, *, actor: Actor
) -> bool:
    """Mark or unmark a person of the team as one of its leaders (K398.3);
    whether it changed. A workspace Owner or a leader of the team
    (TeamChangeNotAllowed); a team may have several leaders or none. Only
    someone in the team (NotInTeam). Mirror state: asking for what is
    already so changes and publishes nothing. Published as `team.changed`
    with `leader`.

    UI-only (ADR-001, Teams). Raises TeamNotFound.
    """
    with transaction.atomic():
        team = _teams.lock_people_team(workspace_id, team_id, actor)
        if not team_gateway.is_in(team.pk, person_id):
            raise NotInTeam()
        if not team_gateway.set_leader(team.pk, person_id, is_leader):
            return False
        revision = team_gateway.bump_revision(team.pk)
        details = {"leader": {**_teams.named(person_id), "is_leader": is_leader}}
        _teams.publish(workspace_id, team.pk, team.name, actor, revision, details)
        return True

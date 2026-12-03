from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.workspaces.domain.exceptions import MemberNotFound
from apps.workspaces.gateways import membership_gateway, team_gateway
from apps.workspaces.usecases import _teams
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, team_id: int, person_id: int, *, actor: Actor) -> bool:
    """Put a person of the workspace in a team (K398.3); whether they were
    added. A workspace Owner or a leader of the team (TeamChangeNotAllowed);
    only an active person of the workspace (MemberNotFound): bringing
    someone in is the workspace invitation (K141). Mirror state: someone
    already in it changes and publishes nothing. Published as
    `team.changed` with `added`.

    UI-only (ADR-001, Teams). Raises TeamNotFound.
    """
    with transaction.atomic():
        team = _teams.lock_people_team(workspace_id, team_id, actor)
        if not membership_gateway.is_active_member(workspace_id, person_id):
            raise MemberNotFound()
        if not team_gateway.add_member(team.pk, person_id):
            return False
        revision = team_gateway.bump_revision(team.pk)
        details = {"added": _teams.named(person_id)}
        _teams.publish(workspace_id, team.pk, team.name, actor, revision, details)
        return True

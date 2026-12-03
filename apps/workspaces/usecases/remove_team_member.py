from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.workspaces.gateways import team_gateway
from apps.workspaces.usecases import _teams
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, team_id: int, person_id: int, *, actor: Actor) -> bool:
    """Take a person out of a team (K398.3); whether they were in it. A
    workspace Owner or a leader of the team (TeamChangeNotAllowed), a
    leader also themselves: a team may have no leader (request 464
    default 5). They stop opening its Team boards and, as a leader, its
    other boards; boards they were added to by name stay (default 6).
    Mirror state: someone not in it changes and publishes nothing.
    Published as `team.changed` with `removed`.

    UI-only (ADR-001, Teams). Raises TeamNotFound.
    """
    with transaction.atomic():
        team = _teams.lock_people_team(workspace_id, team_id, actor)
        if not team_gateway.remove_member(team.pk, person_id):
            return False
        revision = team_gateway.bump_revision(team.pk)
        details = {"removed": _teams.named(person_id)}
        _teams.publish(workspace_id, team.pk, team.name, actor, revision, details)
        return True

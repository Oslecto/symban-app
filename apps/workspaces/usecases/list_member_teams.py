from apps.workspaces.domain.teams import MemberTeam
from apps.workspaces.gateways import team_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int) -> dict[int, tuple[MemberTeam, ...]]:
    """Each person's teams in the workspace, by team name, with whether they
    lead it: the Members page shows them, read only (K398.5, request 464
    default 9). Someone in no team is left out. Read-only, so it takes no
    actor."""
    teams: dict[int, list[MemberTeam]] = {}
    for team in team_gateway.list_teams(workspace_id):
        for row in team.members.all():
            teams.setdefault(row.person_id, []).append(MemberTeam(team.name, row.is_leader))
    return {person: tuple(rows) for person, rows in teams.items()}

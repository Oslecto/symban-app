from apps.boards.domain.access import NewBoardTeams, TeamChoice, preselected_team
from apps.boards.gateways import board_access_gateway
from apps.workspaces.gateways import team_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, person_id: int) -> NewBoardTeams:
    """The teams "New board" offers a person (K398.5, request 464 default
    3): their own teams, every team for an Owner (what create_board
    accepts), by name; and the one it preselects, their team when they are
    in exactly one. Read-only, so it takes no actor."""
    teams = team_gateway.list_teams(workspace_id)
    own = [t.pk for t in teams if any(row.person_id == person_id for row in t.members.all())]
    is_owner = board_access_gateway.is_owner(workspace_id, person_id)
    return NewBoardTeams(
        teams=tuple(TeamChoice(t.pk, t.name) for t in teams if is_owner or t.pk in own),
        preselected=preselected_team(own),
    )

from typing import TYPE_CHECKING

from apps.agents.usecases import check_reach
from apps.boards.domain.access import BoardVisibility, TeamChoice, Viewer, can_manage_access
from apps.boards.domain.board_rows import BoardRow, people_count, your_access
from apps.boards.gateways import board_access_gateway, board_gateway
from apps.boards.usecases import _access
from apps.workspaces.domain.entities import Role
from apps.workspaces.gateways import team_gateway
from apps.workspaces.usecases import list_members
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.boards.models import Board
    from apps.workspaces.models import Team


@user_action("list_boards")
def execute(viewer: Viewer, *, archived: bool | None = None) -> list[BoardRow]:
    """The boards the viewer reaches, by name, as the "Boards" area (K403)
    and the MCP `list_boards` tool show them: visibility, team, how many
    people open each and why the viewer does. Active and archived alike;
    `archived` keeps only one kind. A board out of reach is not listed.
    Read-only, so it takes no actor."""
    workspace_id = viewer.workspace_id
    boards = board_gateway.list_every_board(workspace_id, check_reach.board_ids(viewer))
    if archived is not None:
        boards = [board for board in boards if (board.archived_at is not None) == archived]
    people = list_members.execute(workspace_id)
    everyone = {member.person.id for member in people}
    is_owner = any(m.person.id == viewer.person_id and m.role == Role.OWNER for m in people)
    teams = {team.pk: team for team in team_gateway.list_teams(workspace_id)}
    members = board_access_gateway.member_ids_by_board([board.pk for board in boards])
    return [
        _row(board, viewer, is_owner, everyone, members.get(board.pk, set()), teams)
        for board in boards
    ]


def _row(
    board: "Board",
    viewer: Viewer,
    is_owner: bool,
    everyone: set[int],
    member_ids: set[int],
    teams: dict[int, "Team"],
) -> BoardRow:
    visibility = BoardVisibility(board.visibility)
    team = teams.get(board.team_id) if board.team_id is not None else None
    shape = _access.shape(visibility, team)
    person = viewer.person_id
    is_leader = person in shape.team_leaders
    return BoardRow(
        id=board.pk,
        name=board.name,
        archived_at=board.archived_at,
        visibility=visibility,
        team=None if team is None else TeamChoice(id=team.pk, name=team.name),
        people_count=people_count(
            visibility,
            everyone=everyone,
            member_ids=member_ids,
            team_members=shape.team_members,
            team_leaders=shape.team_leaders,
        ),
        your_access=your_access(
            visibility,
            is_owner=is_owner,
            is_member=person in member_ids,
            in_team=person in shape.team_members,
            is_leader=is_leader,
        ),
        # Only a person manages access (_access.lock_managed_board): an
        # agent token has no person behind it.
        can_manage=person is not None
        and can_manage_access(
            is_owner=is_owner, is_creator=board.created_by_id == person, is_leader=is_leader
        ),
    )

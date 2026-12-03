from collections.abc import Iterable
from typing import TYPE_CHECKING

from apps.boards.domain.access import (
    BoardAccess,
    BoardVisibility,
    TeamChoice,
    TeamOpener,
    can_access,
    can_manage_access,
    losing_access,
)
from apps.boards.domain.exceptions import TeamNotAvailable
from apps.boards.gateways import board_access_gateway, board_gateway
from apps.boards.usecases import _access
from apps.workspaces.domain.entities import Role
from apps.workspaces.gateways import team_gateway
from apps.workspaces.usecases import list_members
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.workspaces.models import Team


@user_action(ui_only=True)
def execute(
    workspace_id: int,
    board_id: int,
    person_id: int,
    to: tuple[BoardVisibility, int | None] | None = None,
) -> BoardAccess:
    """Who opens a board and who may change it, as its Access page shows
    them to `person_id` (K395.6, K398.4). `to` is a change the page asks to
    confirm, a visibility and a team: `losing` names who would stop
    opening the board with it. A team the person may not give the board
    raises TeamNotAvailable before anything is listed, as setting it
    would. Read-only, so it takes no actor; the page checked the person
    reaches the board (BoardReachMiddleware).

    Raises BoardNotFound for a board of another workspace.
    """
    board = board_gateway.get_board(workspace_id, board_id)
    people = list_members.execute(workspace_id)
    teams = {team.pk: team for team in team_gateway.list_teams(workspace_id)}
    member_ids = set(board_access_gateway.member_ids(board_id))
    owner_ids = {m.person.id for m in people if m.role == Role.OWNER}
    everyone = [m.person for m in people]
    is_owner = person_id in owner_ids
    visibility = BoardVisibility(board.visibility)
    team = teams.get(board.team_id) if board.team_id is not None else None
    now = _access.shape(visibility, team)
    opens_by_team = now.team_members if visibility is BoardVisibility.TEAM else now.team_leaders
    via_team = opens_by_team - member_ids
    choices = _choices(teams.values(), board.team_id, person_id, is_owner=is_owner)
    losing: set[int] = set()
    if to is not None:
        if to[1] is not None and to[1] not in {choice.id for choice in choices}:
            raise TeamNotAvailable()
        after = _access.shape(to[0], teams.get(to[1]) if to[1] is not None else None)
        losing = set(
            losing_access(
                before=now,
                after=after,
                everyone=[p.id for p in everyone],
                member_ids=member_ids,
                owner_ids=owner_ids,
            )
        )
    return BoardAccess(
        board_id=board.pk,
        visibility=visibility,
        team=_choice(team),
        teams=choices,
        members=tuple(p for p in everyone if p.id in member_ids),
        via_team=tuple(
            TeamOpener(person=p, is_leader=p.id in now.team_leaders)
            for p in everyone
            if p.id in via_team
        ),
        owners=tuple(p for p in everyone if p.id in owner_ids - member_ids - via_team),
        addable=tuple(p for p in everyone if p.id not in member_ids),
        everyone=len(everyone),
        losing=tuple(p for p in everyone if p.id in losing),
        can_manage=can_manage_access(
            is_owner=is_owner,
            is_creator=board.created_by_id == person_id,
            is_leader=person_id in now.team_leaders,
        ),
        owner_only=is_owner
        and not can_access(
            visibility,
            is_owner=False,
            is_member=person_id in member_ids,
            in_team=person_id in now.team_members,
            is_leader=person_id in now.team_leaders,
        ),
    )


def _choice(team: "Team | None") -> TeamChoice | None:
    return None if team is None else TeamChoice(id=team.pk, name=team.name)


def _choices(
    teams: "Iterable[Team]", current: int | None, person_id: int, *, is_owner: bool
) -> tuple[TeamChoice, ...]:
    """What _access.chosen_team accepts: every team for an Owner, else the
    person's teams and the board's own, by name."""
    return tuple(
        TeamChoice(id=team.pk, name=team.name)
        for team in teams
        if is_owner
        or team.pk == current
        or any(row.person_id == person_id for row in team.members.all())
    )

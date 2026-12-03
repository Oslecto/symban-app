from typing import TYPE_CHECKING

from apps.boards.gateways import board_access_gateway
from apps.workspaces.domain.entities import Person
from apps.workspaces.domain.exceptions import TeamNotFound
from apps.workspaces.domain.people import build_person
from apps.workspaces.domain.teams import (
    TeamBoard,
    TeamDetail,
    TeamPerson,
    TeamsPage,
    TeamSummary,
    can_manage_people,
)
from apps.workspaces.gateways import membership_gateway, team_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from apps.workspaces.models import Team


@user_action(ui_only=True)
def execute(workspace_id: int, person_id: int, team_id: int | None = None) -> TeamsPage:
    """The Teams page (K398.3) as `person_id` reads it: every team of the
    workspace, and the one `team_id` names (the first one when None) with
    its people and the boards of it the person opens. Everyone in the
    workspace reads it; a board out of the person's reach is neither
    listed nor counted.

    UI-only (ADR-001, Teams). Raises TeamNotFound for a team that is not
    the workspace's.
    """
    teams = team_gateway.list_teams(workspace_id)
    opened = board_access_gateway.accessible_board_ids(workspace_id, person_id)
    counts = team_gateway.board_counts(workspace_id, opened)
    is_owner = membership_gateway.is_owner(workspace_id, person_id)
    summaries = tuple(_summary(team, counts.get(team.pk, 0)) for team in teams)
    selected = _selected(teams, team_id)
    detail = None
    if selected is not None:
        detail = _detail(workspace_id, selected, teams, opened, person_id, is_owner=is_owner)
    return TeamsPage(teams=summaries, selected=detail, is_owner=is_owner)


def _selected(teams: "list[Team]", team_id: int | None) -> "Team | None":
    if team_id is None:
        return teams[0] if teams else None
    team = next((team for team in teams if team.pk == team_id), None)
    if team is None:
        raise TeamNotFound()
    return team


def _person(user: "User") -> Person:
    return build_person(user.pk, user.first_name, user.last_name, user.get_username())


def _by_name(people: list[TeamPerson]) -> tuple[TeamPerson, ...]:
    return tuple(sorted(people, key=lambda p: p.person.display_name.casefold()))


def _summary(team: "Team", boards: int) -> TeamSummary:
    rows = team.members.all()
    leaders = sorted(_person(row.person).display_name for row in rows if row.is_leader)
    return TeamSummary(
        id=team.pk, name=team.name, people=len(rows), boards=boards, leaders=tuple(leaders)
    )


def _detail(
    workspace_id: int,
    team: "Team",
    teams: "list[Team]",
    opened: set[int],
    person_id: int,
    *,
    is_owner: bool,
) -> TeamDetail:
    rows = list(team.members.all())
    people = [
        TeamPerson(
            person=_person(row.person),
            is_leader=row.is_leader,
            also_in=tuple(
                other.name
                for other in teams
                if other.pk != team.pk
                and any(m.person_id == row.person_id for m in other.members.all())
            ),
        )
        for row in rows
    ]
    inside = {row.person_id for row in rows}
    addable = [
        _person(m.user)
        for m in membership_gateway.list_members(workspace_id)
        if m.user_id not in inside and m.user.is_active
    ]
    leads = any(row.person_id == person_id and row.is_leader for row in rows)
    return TeamDetail(
        id=team.pk,
        name=team.name,
        people=_by_name(people),
        boards=tuple(TeamBoard(*board) for board in team_gateway.boards(team.pk, opened)),
        addable=tuple(sorted(addable, key=lambda p: p.display_name.casefold())),
        can_manage=can_manage_people(is_owner=is_owner, is_leader=leads),
    )

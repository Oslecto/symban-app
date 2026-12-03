"""Who opens which board (K395): the board members table and the access
filter every listing and lookup of a board goes through.

The filter takes the workspace and the person and reads the person's
role in that workspace itself (K395.1 review): a caller cannot pass an
owner flag from another workspace, and a board member row left behind by
someone who left the workspace opens nothing. `person_id` None is a
request with no person behind it (a workspace credential whose person was
deleted); a person who is not in the workspace counts the same. Both open
the workspace boards only. Teams (K398) count the same way: a team row
opens boards only while its person is in the workspace.

The filter is the query form of apps/boards/domain/access.py
`can_access`, and `opener_ids` the same rule from the people's side
(K412); test_board_access_gateway checks all three agree.
"""

from collections.abc import Collection

from django.db.models import BooleanField, Exists, ExpressionWrapper, OuterRef, Q, QuerySet

from apps.boards.domain.access import BoardVisibility
from apps.boards.models import Board, BoardMember
from apps.workspaces.domain.entities import Role
from apps.workspaces.models import Membership, TeamMember


def add_member(board_id: int, person_id: int) -> bool:
    """Add a person to a board; False when they already were (the unique
    constraint keeps one row), so a replayed call changes nothing."""
    _, created = BoardMember.objects.get_or_create(board_id=board_id, person_id=person_id)
    return created


def remove_member(board_id: int, person_id: int) -> bool:
    """Take a person off a board; False when they were not on it."""
    deleted, _ = BoardMember.objects.filter(board_id=board_id, person_id=person_id).delete()
    return deleted > 0


def member_ids(board_id: int) -> list[int]:
    """The board's members, by person id."""
    members = BoardMember.objects.filter(board_id=board_id).order_by("person_id")
    return list(members.values_list("person_id", flat=True))


def member_ids_by_board(board_ids: Collection[int]) -> dict[int, set[int]]:
    """The members of each of `board_ids`, by person id, in one query; a
    board with none is left out."""
    members: dict[int, set[int]] = {}
    rows = BoardMember.objects.filter(board_id__in=board_ids).values_list("board_id", "person_id")
    for board_id, person_id in rows:
        members.setdefault(board_id, set()).add(person_id)
    return members


def member_board_ids(person_id: int) -> set[int]:
    """The boards the person was added to."""
    return set(BoardMember.objects.filter(person_id=person_id).values_list("board_id", flat=True))


def is_owner(workspace_id: int, person_id: int) -> bool:
    """Whether the person is an Owner of that workspace (K141)."""
    return Membership.objects.filter(
        workspace_id=workspace_id, user_id=person_id, role=Role.OWNER
    ).exists()


def set_access(board_id: int, visibility: BoardVisibility, team_id: int | None) -> bool:
    """Set who opens the board, its visibility and its team together
    (compare and set, K398.4): False when it already was so. One UPDATE,
    so the board never passes through a state board_team_matches_visibility
    refuses (a workspace board with a team)."""
    same_team = Q(team_id__isnull=True) if team_id is None else Q(team_id=team_id)
    changed = (
        Board.objects.filter(pk=board_id)
        .exclude(same_team, visibility=visibility.value)
        .update(visibility=visibility.value, team_id=team_id)
    )
    return changed == 1


def _accessible(workspace_id: int, person_id: int | None) -> Q:
    role = None
    if person_id is not None:
        role = (
            Membership.objects.filter(user_id=person_id, workspace_id=workspace_id)
            .values_list("role", flat=True)
            .first()
        )
    in_workspace = Q(workspace_id=workspace_id)
    if role == Role.OWNER:
        return in_workspace
    if role is None:
        return in_workspace & Q(visibility=BoardVisibility.WORKSPACE.value)
    return in_workspace & (_plain(workspace_id, person_id) | _led(workspace_id, person_id))


def _teams(workspace_id: int, person_id: int | None) -> QuerySet[TeamMember]:
    # Subqueries, not lists: every filter stays one query (K398).
    return TeamMember.objects.filter(person_id=person_id, team__workspace_id=workspace_id)


def _plain(workspace_id: int, person_id: int | None) -> Q:
    """What opens a board to someone in the workspace with no Owner role
    and leading no team: the workspace's, added by name, or a Team board
    of one of their teams."""
    teams = _teams(workspace_id, person_id)
    return (
        Q(visibility=BoardVisibility.WORKSPACE.value)
        | Q(Exists(BoardMember.objects.filter(board=OuterRef("pk"), person_id=person_id)))
        | Q(visibility=BoardVisibility.TEAM.value, team_id__in=teams.values("team_id"))
    )


def _led(workspace_id: int, person_id: int | None) -> Q:
    """A board of a team the person leads: open to them whatever else."""
    return Q(team_id__in=_teams(workspace_id, person_id).filter(is_leader=True).values("team_id"))


def accessible_board_ids(workspace_id: int, person_id: int | None) -> set[int]:
    """Ids of the workspace's boards the person opens, archived ones
    included (whether to list those is the caller's choice)."""
    boards = Board.objects.filter(_accessible(workspace_id, person_id))
    return set(boards.values_list("id", flat=True).distinct())


def apart_board_ids(workspace_id: int, person_id: int) -> tuple[set[int], set[int]]:
    """The boards the person opens only as a workspace Owner, and those they
    open only as a leader of its team (K398.5: the switcher's "Owner
    access" and "Leader access"), archived ones included. One query: the
    board page counts them. Both empty for someone not in the workspace."""
    member = Membership.objects.filter(user_id=person_id, workspace_id=workspace_id)
    rows = (
        Board.objects.filter(Exists(member), workspace_id=workspace_id)
        .exclude(_plain(workspace_id, person_id))
        .annotate(
            led=ExpressionWrapper(_led(workspace_id, person_id), output_field=BooleanField()),
            owner=Exists(member.filter(role=Role.OWNER)),
        )
        .values_list("id", "led", "owner")
    )
    owner = {board for board, led, is_owner in rows if is_owner and not led}
    leader = {board for board, led, _ in rows if led}
    return owner, leader


def led_board_ids(workspace_id: int, person_id: int) -> set[int]:
    """Ids of the workspace's boards of the teams the person leads,
    archived ones included: the access filter's leader clause alone
    (K400.3, Reports for leaders). A board they open for another reason (a
    workspace board, one they were added to) is not in it. Like the filter,
    a team row counts only while its person is in the workspace: the caller
    checks that first (it reads their role)."""
    boards = Board.objects.filter(Q(workspace_id=workspace_id) & _led(workspace_id, person_id))
    return set(boards.values_list("id", flat=True))


def can_access(workspace_id: int, board_id: int, person_id: int | None) -> bool:
    """Whether the person opens this board of `workspace_id`. False for a
    board that does not exist or is another workspace's: callers answer
    all three the same way ("not found")."""
    return Board.objects.filter(_accessible(workspace_id, person_id), pk=board_id).exists()


def opener_ids(workspace_id: int, board_id: int) -> set[int]:
    """Ids of the people of `workspace_id` who open the board (K412): who
    the card's assignee picker and @ offer, and whom a new mention may
    name. The same decision as can_access, read from the people's side;
    empty for a board that does not exist or is another workspace's."""
    board = Board.objects.filter(pk=board_id, workspace_id=workspace_id).first()
    if board is None:
        return set()
    people = Membership.objects.filter(workspace_id=workspace_id)
    if board.visibility == BoardVisibility.WORKSPACE:
        return set(people.values_list("user_id", flat=True))
    person = OuterRef("user_id")
    opens = Q(role=Role.OWNER) | Q(
        Exists(BoardMember.objects.filter(board_id=board_id, person_id=person))
    )
    if board.team_id is not None:
        team = TeamMember.objects.filter(team_id=board.team_id, person_id=person)
        opens |= Q(Exists(team.filter(is_leader=True)))
        if board.visibility == BoardVisibility.TEAM:
            opens |= Q(Exists(team))
    return set(people.filter(opens).values_list("user_id", flat=True))

"""Who may open a board (K395 phase 1, K398 teams).

A board is open to the whole workspace (as every board was before K395),
to its team (K398) or private to its members. A team's leaders open
every board of the team. A workspace owner opens every board of the
workspace, members or not, so a private board never ends up with nobody
able to reach it. There are no per-board roles: who opens a board reads
and writes it.

This is the rule. `board_access_gateway` holds the same decision as a
query filter, and its test checks both answer alike for every case.
"""

from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum

from apps.boards.domain.exceptions import LastPrivateMember, TeamRequired
from apps.workspaces.domain.entities import Person


class BoardVisibility(StrEnum):
    WORKSPACE = "workspace"
    PRIVATE = "private"
    TEAM = "team"


def can_access(
    visibility: BoardVisibility, *, is_owner: bool, is_member: bool, in_team: bool, is_leader: bool
) -> bool:
    """Whether a person of the board's workspace opens it: `is_owner` is
    their workspace role, `is_member` whether they were added to the board,
    `in_team` whether they are in the board's team and `is_leader` whether
    they lead it (K398). A leader opens every board of the team, private
    ones too (request 449, decision 5); a private board's team opens it to
    no one else (request 464, default 1)."""
    if is_owner or is_member or is_leader:
        return True
    if visibility is BoardVisibility.TEAM:
        return in_team
    return visibility is BoardVisibility.WORKSPACE


@dataclass(frozen=True)
class Viewer:
    """Who reads or writes, as the access checks see it (K395.2/.3): the
    workspace, the person behind the request (None when there is none)
    and, for an agent token, the agent it is. An MCP credential gives one
    (AuthContext.viewer); a page gives the signed-in person (K395.4)."""

    workspace_id: int
    person_id: int | None = None
    agent_id: int | None = None


def can_manage_access(*, is_owner: bool, is_creator: bool, is_leader: bool) -> bool:
    """Who changes who opens a board (K395.6): its creator, the leaders of
    its team (K398.4, request 449 decision 10) and the workspace Owners.
    Everyone who opens it can read its Access page."""
    return is_owner or is_creator or is_leader


def team_for(visibility: BoardVisibility, team_id: int | None) -> int | None:
    """The team a board keeps with `visibility` (K398.4): a Team board
    needs one (TeamRequired), a private one may have one (request 464,
    default 1), a workspace board has none, whatever was chosen."""
    if visibility is BoardVisibility.WORKSPACE:
        return None
    if visibility is BoardVisibility.TEAM and team_id is None:
        raise TeamRequired()
    return team_id


def check_removable(
    visibility: BoardVisibility, *, member_ids: Collection[int], person_id: int
) -> None:
    """Raise LastPrivateMember when removing `person_id` would leave a
    private board without members: only the Owners would open it then.
    A workspace board loses nobody by it, so it allows it."""
    left = [member for member in member_ids if member != person_id]
    if visibility is BoardVisibility.PRIVATE and not left:
        raise LastPrivateMember()


def preselected_team(own: Collection[int]) -> int | None:
    """The team "New board" preselects (K398.5, request 464 default 3):
    the person's team when they are in exactly one, else none (and the
    form starts on Workspace)."""
    teams = list(own)
    return teams[0] if len(teams) == 1 else None


@dataclass(frozen=True)
class Shape:
    """Who a board opens to besides its members and the Owners: its
    visibility and, when it has a team, that team's people and leaders."""

    visibility: BoardVisibility
    team_members: frozenset[int] = frozenset()
    team_leaders: frozenset[int] = frozenset()


def losing_access(
    *,
    before: Shape,
    after: Shape,
    everyone: Collection[int],
    member_ids: Collection[int],
    owner_ids: Collection[int],
) -> tuple[int, ...]:
    """Who stops opening a board when its shape goes from `before` to
    `after` (K395.6, K398.4): the people of the workspace who open it now
    and will not, in the order given. The Access page lists them before it
    asks to confirm."""
    members, owners = set(member_ids), set(owner_ids)

    def opens(shape: Shape, person: int) -> bool:
        return can_access(
            shape.visibility,
            is_owner=person in owners,
            is_member=person in members,
            in_team=person in shape.team_members,
            is_leader=person in shape.team_leaders,
        )

    return tuple(p for p in everyone if opens(before, p) and not opens(after, p))


@dataclass(frozen=True)
class TeamChoice:
    """A team as the Access page names it."""

    id: int
    name: str


@dataclass(frozen=True)
class ApartAccess:
    """The boards a person opens only as an Owner, and only as a leader."""

    owner: frozenset[int]
    leader: frozenset[int]


@dataclass(frozen=True)
class NewBoardTeams:
    """The teams "New board" offers (K398.5) and the one it preselects."""

    teams: tuple[TeamChoice, ...]
    preselected: int | None


@dataclass(frozen=True)
class TeamOpener:
    """Someone who opens the board through its team, not by name: on a
    Team board a person of the team, on a private one a leader of it."""

    person: Person
    is_leader: bool


@dataclass(frozen=True)
class BoardAccess:
    """What a board's Access page shows to one person (K395.6, K398.4)."""

    board_id: int
    visibility: BoardVisibility
    # The board's team, if it has one.
    team: TeamChoice | None
    # The teams this person may give the board (all of them for an Owner);
    # empty when the workspace has none, and the page offers no Team.
    teams: tuple[TeamChoice, ...]
    # Added by name, by display name.
    members: tuple[Person, ...]
    # Who opens it through its team and is not added by name.
    via_team: tuple[TeamOpener, ...]
    # Workspace Owners who open it neither by name nor through its team:
    # they open every board anyway.
    owners: tuple[Person, ...]
    # People of the workspace who are not members yet.
    addable: tuple[Person, ...]
    # How many people the workspace has.
    everyone: int
    # Who would stop opening it with the change the page asks to confirm
    # (losing_access); empty when there is none.
    losing: tuple[Person, ...]
    # Whether this person changes it (can_manage_access).
    can_manage: bool
    # Whether this person opens it only because they are an Owner.
    owner_only: bool

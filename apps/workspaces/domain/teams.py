"""Teams (K398): groups of people of a workspace. A board may belong to a
team (apps/boards/domain/access.py says what that opens); this module
holds the rules of the teams themselves.

Request 464, default 5: only a workspace Owner creates, renames or
deletes a team; the Owner and the team's leaders add and remove its
people and mark its leaders; a team may have no leader.
"""

from dataclasses import dataclass

from apps.workspaces.domain.entities import Person
from apps.workspaces.domain.exceptions import InvalidTeamName

# Mirrors `Team.name` (max_length=80), like board names.
MAX_TEAM_NAME_LENGTH = 80


def normalize_team_name(name: str) -> str:
    """Collapse internal whitespace and strip the ends.

    Raises InvalidTeamName when nothing is left or the result is too long.
    """
    normalized = " ".join(name.split())
    if not normalized:
        raise InvalidTeamName("Team name is required.")
    if len(normalized) > MAX_TEAM_NAME_LENGTH:
        raise InvalidTeamName(f"Team name must be at most {MAX_TEAM_NAME_LENGTH} characters.")
    return normalized


def can_manage_people(*, is_owner: bool, is_leader: bool) -> bool:
    """Who adds and removes a team's people and marks its leaders."""
    return is_owner or is_leader


@dataclass(frozen=True)
class TeamPerson:
    """A person of a team as the Teams page shows them."""

    person: Person
    is_leader: bool
    # The person's other teams, by name.
    also_in: tuple[str, ...]


@dataclass(frozen=True)
class TeamBoard:
    """A board of a team that the viewer opens."""

    id: int
    name: str
    # BoardVisibility's value ("team" or "private"): the boards app's enum
    # stays out of this domain.
    visibility: str


@dataclass(frozen=True)
class TeamSummary:
    """A row of the Teams page's list."""

    id: int
    name: str
    people: int
    # Boards of the team the viewer opens.
    boards: int
    leaders: tuple[str, ...]


@dataclass(frozen=True)
class TeamDetail:
    """The selected team on the Teams page."""

    id: int
    name: str
    people: tuple[TeamPerson, ...]
    boards: tuple[TeamBoard, ...]
    # People of the workspace not in the team yet.
    addable: tuple[Person, ...]
    # Whether the viewer changes its people (can_manage_people).
    can_manage: bool


@dataclass(frozen=True)
class TeamsPage:
    teams: tuple[TeamSummary, ...]
    selected: TeamDetail | None
    # Whether the viewer creates, renames and deletes teams.
    is_owner: bool


@dataclass(frozen=True)
class MemberTeam:
    """A team of a person, as the Members page shows it (K398.5)."""

    name: str
    is_leader: bool

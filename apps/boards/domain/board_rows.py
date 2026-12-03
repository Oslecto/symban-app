"""The boards as the "Boards" area lists them (K403): one row per board
the viewer opens, with who it opens to and why the viewer opens it. The
MCP `list_boards` tool returns the same rows (ADR-001)."""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from apps.boards.domain.access import BoardVisibility, TeamChoice


class YourAccess(StrEnum):
    """Why the viewer opens a board, in the order the area checks them."""

    WORKSPACE = "workspace"
    ADDED = "added"
    TEAM_MEMBER = "team_member"
    LEADER = "leader"
    OWNER = "owner"
    # An agent token opens its own agent's board, whatever its visibility.
    AGENT = "agent"


def your_access(
    visibility: BoardVisibility, *, is_owner: bool, is_member: bool, in_team: bool, is_leader: bool
) -> YourAccess:
    """Why a viewer opens a board they reach, with the flags of
    access.can_access: the first that holds of the workspace, added by
    name, its team (a Team board), leading its team, the Owner role. A
    board none of them opens is reached only by an agent token, as its
    own agent's board (check_reach.board_ids)."""
    if visibility is BoardVisibility.WORKSPACE:
        return YourAccess.WORKSPACE
    if is_member:
        return YourAccess.ADDED
    if visibility is BoardVisibility.TEAM and in_team:
        return YourAccess.TEAM_MEMBER
    if is_leader:
        return YourAccess.LEADER
    if is_owner:
        return YourAccess.OWNER
    return YourAccess.AGENT


def people_count(
    visibility: BoardVisibility,
    *,
    everyone: Collection[int],
    member_ids: Collection[int],
    team_members: Collection[int],
    team_leaders: Collection[int],
) -> int:
    """How many people of the workspace (`everyone`) open the board other
    than by the Owner role, as its Access page lists them: everyone for a
    workspace board, else those added by name and those its team opens it
    to (all of the team on a Team board, its leaders on a private one)."""
    if visibility is BoardVisibility.WORKSPACE:
        return len(everyone)
    opens = {*member_ids, *team_leaders}
    if visibility is BoardVisibility.TEAM:
        opens.update(team_members)
    return len(opens & set(everyone))


@dataclass(frozen=True)
class BoardRow:
    """One board as the area and list_boards show it to one viewer."""

    id: int
    name: str
    archived_at: datetime | None
    visibility: BoardVisibility
    team: TeamChoice | None
    people_count: int
    your_access: YourAccess
    # Whether the viewer changes its access (access.can_manage_access):
    # "Manage access", else "See access".
    can_manage: bool

    @property
    def archived(self) -> bool:
        return self.archived_at is not None


@dataclass(frozen=True)
class BoardFilter:
    """The area's tab, search and filters, as the query string asks."""

    archived: bool = False
    q: str = ""
    visibility: BoardVisibility | None = None
    team_id: int | None = None


@dataclass(frozen=True)
class ManagePage:
    """What the area shows: the rows of the tab that pass the filter, the
    current board first; both tabs' counts; the teams to filter by."""

    rows: tuple[BoardRow, ...]
    active_count: int
    archived_count: int
    teams: tuple[TeamChoice, ...]
    current_id: int | None
    filtering: bool


def manage_page(
    rows: Iterable[BoardRow], board_filter: BoardFilter, *, current_id: int | None
) -> ManagePage:
    """The area for `rows` (by name) with `board_filter`; `current_id` is
    the board the person has open, listed first when it is in the tab."""
    every = tuple(rows)
    tab = [row for row in every if row.archived == board_filter.archived]
    shown = [row for row in tab if _passes(row, board_filter)]
    # The open board is active: an archived one opens its summary instead.
    current = current_id if any(r.id == current_id and not r.archived for r in tab) else None
    shown.sort(key=lambda row: row.id != current)
    teams = {row.team.id: row.team for row in every if row.team is not None}
    return ManagePage(
        rows=tuple(shown),
        active_count=sum(1 for row in every if not row.archived),
        archived_count=sum(1 for row in every if row.archived),
        teams=tuple(sorted(teams.values(), key=lambda team: team.name.casefold())),
        current_id=current,
        filtering=bool(board_filter.q or board_filter.visibility or board_filter.team_id),
    )


def _passes(row: BoardRow, board_filter: BoardFilter) -> bool:
    if board_filter.q.casefold() not in row.name.casefold():
        return False
    if board_filter.visibility is not None and row.visibility is not board_filter.visibility:
        return False
    team_id = None if row.team is None else row.team.id
    return board_filter.team_id is None or team_id == board_filter.team_id

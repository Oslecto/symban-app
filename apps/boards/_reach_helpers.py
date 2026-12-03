"""The ways a board is kept from a Member of its workspace (K395 phase 1,
K398 teams), shared by the leak suites of the pages (core/test_reach.py)
and of the MCP tools (apps/mcp/test_reach.py). Each way also names an
insider: someone the same rule lets in, so a filter that hid every board
would fail the suites too.

- private: a Private board without a team; the insider was added to it.
- other_team: a Team board of team Y; the outsider is in team X, the
  insider in Y.
- my_team_private: a Private board of team X; the outsider is a plain
  member of X, the insider leads X (request 464, default 1).
- other_leader: a Private board of team Y; the outsider leads team X, the
  insider leads Y.
"""

from dataclasses import dataclass
from typing import Any

from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory, BoardMemberFactory, ColumnFactory
from apps.workspaces.factories import TeamFactory, TeamMemberFactory

HIDDEN = ["private", "other_team", "my_team_private", "other_leader"]


def hidden_board(way: str, workspace_id: int, *, outsider: int, insider: int, **fields: Any) -> int:
    """The id of a new board of the workspace that `outsider` does not
    open and `insider` does, the `way` says how (see HIDDEN). `fields`
    (Any: any BoardFactory field) go to the board."""
    if way == "private":
        board = BoardFactory.create(
            workspace_id=workspace_id, visibility=BoardVisibility.PRIVATE, **fields
        )
        BoardMemberFactory.create(board=board, person_id=insider)
        return board.id
    mine, theirs = TeamFactory.create_batch(2, workspace_id=workspace_id)
    if way == "other_team":
        TeamMemberFactory.create(team=mine, person_id=outsider)
        TeamMemberFactory.create(team=theirs, person_id=insider)
        visibility, team = BoardVisibility.TEAM, theirs
    elif way == "my_team_private":
        TeamMemberFactory.create(team=mine, person_id=outsider)
        TeamMemberFactory.create(team=mine, person_id=insider, is_leader=True)
        visibility, team = BoardVisibility.PRIVATE, mine
    elif way == "other_leader":
        TeamMemberFactory.create(team=mine, person_id=outsider, is_leader=True)
        TeamMemberFactory.create(team=theirs, person_id=insider, is_leader=True)
        visibility, team = BoardVisibility.PRIVATE, theirs
    else:
        raise ValueError(f"Unknown way to hide a board: {way}")
    board = BoardFactory.create(
        workspace_id=workspace_id, visibility=visibility, team=team, **fields
    )
    return board.id


@dataclass(frozen=True)
class TwoColumns:
    """A board and its two columns, the last one its done column."""

    id: int
    first: int
    done: int


def led_and_shared(
    workspace_id: int, *, leader: int, colleague: int
) -> tuple[TwoColumns, TwoColumns]:
    """K415, the Reports leak cases: `leader` leads team X, with a Team
    board of X ("Led"), and was only added to a Team board of team Z
    ("Shared", K398: a board member of another team's board), as was
    `colleague`, who is in X too."""
    led_team, other_team = TeamFactory.create_batch(2, workspace_id=workspace_id)
    TeamMemberFactory.create(team=led_team, person_id=leader, is_leader=True)
    TeamMemberFactory.create(team=led_team, person_id=colleague)
    boards = []
    for name, team in (("Led", led_team), ("Shared", other_team)):
        board = BoardFactory.create(
            workspace_id=workspace_id, name=name, visibility=BoardVisibility.TEAM, team=team
        )
        first, done = ColumnFactory.create_batch(2, board=board)
        boards.append(TwoColumns(board.id, first.id, done.id))
    for person in (leader, colleague):
        BoardMemberFactory.create(board_id=boards[1].id, person_id=person)
    return boards[0], boards[1]

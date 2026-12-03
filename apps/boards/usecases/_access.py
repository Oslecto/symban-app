"""What the board access use cases share (K395.6): who may change a
board's access, and the change they publish to the workspace webhook.
Access is managed on the pages only (ADR-001, Exceptions; the owner 21172)."""

from typing import TYPE_CHECKING

from apps.agents.domain.actors import Actor, ActorKind
from apps.agents.usecases import check_reach
from apps.boards.domain.access import BoardVisibility, Shape, Viewer, can_manage_access
from apps.boards.domain.exceptions import AccessChangeNotAllowed, TeamNotAvailable
from apps.boards.gateways import board_access_gateway, board_gateway, live_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Payload, Subject
from apps.dispatches.usecases import publish_change
from apps.workspaces.domain.people import display_name
from apps.workspaces.gateways import person_gateway, team_gateway

if TYPE_CHECKING:
    from apps.boards.models import Board
    from apps.workspaces.models import Team


def lock_managed_board(workspace_id: int, board_id: int, actor: Actor) -> "Board":
    """The board, locked until the transaction ends, once the acting person
    is known to reach it (BoardNotFound otherwise, like a missing board)
    and to manage it: its creator, a leader of its team or a workspace
    Owner (AccessChangeNotAllowed). Only a person manages access: an agent never
    does, whatever board it belongs to."""
    if actor.kind is not ActorKind.PERSON:
        raise AccessChangeNotAllowed()
    check_reach.board(Viewer(workspace_id, person_id=actor.id), board_id)
    board = board_gateway.lock_board(workspace_id, board_id)
    _check_manager(workspace_id, board, actor.id)
    return board


def _check_manager(workspace_id: int, board: "Board", person_id: int) -> None:
    allowed = can_manage_access(
        is_owner=board_access_gateway.is_owner(workspace_id, person_id),
        is_creator=board.created_by_id == person_id,
        is_leader=board.team_id is not None and team_gateway.is_leader(board.team_id, person_id),
    )
    if not allowed:
        raise AccessChangeNotAllowed()


def publish(workspace_id: int, board: "Board", actor: Actor, details: Payload) -> None:
    """`board.access_changed` to the workspace webhook, keyed by the
    board's revision, like the other board changes (#100: no timeline),
    and the live signal to the workspace's open boards."""
    publish_change.execute(
        actor,
        DispatchEvent.BOARD_ACCESS_CHANGED,
        workspace_id,
        Subject(kind=SubjectKind.BOARD, id=board.pk, name=board.name),
        revision=board_gateway.bump_revision(board.pk),
        details=details,
        board_id=board.pk,
        hint=McpHint(tool="get_board", arguments={"board_id": board.pk}),
    )
    # The open pages read again: one that lost the board answers 404 at once.
    live_gateway.workspace_changed(workspace_id)


def named(person_id: int) -> dict[str, object]:
    """A person as the change names them: id and display name."""
    user = person_gateway.find_person(person_id)
    name = "" if user is None else display_name(user.first_name, user.last_name, user.username)
    return {"id": person_id, "name": name}


def chosen_team(workspace_id: int, current: int | None, team_id: int, person_id: int) -> "Team":
    """The team a person gives a board (K398.4, K398.5): the board's own
    (`current`), or a team of the workspace they are in; any team of it
    for an Owner. Otherwise TeamNotAvailable, also for a team of another
    workspace."""
    team = team_gateway.find(workspace_id, team_id)
    if team is None:
        raise TeamNotAvailable()
    if team.pk == current or board_access_gateway.is_owner(workspace_id, person_id):
        return team
    if not team_gateway.is_in(team.pk, person_id):
        raise TeamNotAvailable()
    return team


def shape(visibility: BoardVisibility, team: "Team | None") -> Shape:
    """Who the board opens to through its team, as the domain sees it."""
    if team is None:
        return Shape(visibility)
    rows = list(team.members.all())
    return Shape(
        visibility,
        team_members=frozenset(row.person_id for row in rows),
        team_leaders=frozenset(row.person_id for row in rows if row.is_leader),
    )


def team_named(team: "Team | None") -> dict[str, object] | None:
    """A team as the change names it: id and name, or None."""
    return None if team is None else {"id": team.pk, "name": team.name}

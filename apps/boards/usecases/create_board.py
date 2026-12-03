from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor, ActorKind
from apps.agents.gateways import event_gateway
from apps.boards.domain.access import BoardVisibility, team_for
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNeedsAPerson, TeamNotAvailable
from apps.boards.domain.key_prefix import normalize_key_prefix
from apps.boards.domain.templates import board_template
from apps.boards.domain.validators import normalize_board_name
from apps.boards.gateways import board_access_gateway, board_gateway, column_gateway
from apps.boards.usecases import _access
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change
from apps.workspaces.gateways import membership_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.credentials import AuthContext
    from apps.agents.domain.events import KeyedEvent
    from apps.boards.models import Board


@user_action("create_board")
def execute(
    workspace_id: int,
    data: BoardData,
    event: "KeyedEvent | None" = None,
    *,
    actor: Actor | None = None,
    credential: "AuthContext | None" = None,
) -> "Board":
    """Create a board in a workspace from user intent, with the columns of
    its template (#12) in the same transaction.

    `event` is set by the MCP `create_board` tool: the (agent, event_id),
    or (workspace token, event_id) for a call without as_agent (K65), is
    recorded before the board, in the same transaction, and a replay answers
    with the board the first call created (CLAUDE.md, "Idempotency"). A call
    that fails rolls the record back, so the agent can retry with the same
    id. The UI passes no event.

    It changes no task, so it takes no actor and writes no timeline entry;
    an audit entry for board changes is undecided (#100). The new board is
    published as `board.created` to the workspace webhook (K31.5.2).
    `actor` (a person from the UI, the calling agent over MCP) is who the
    workspace webhook event names; None publishes it with a null actor.
    `credential` is the MCP call's credential: with no actor, the event
    names it instead (K65).

    `data.key_prefix` starts its card keys (K68), blank for the first
    letter of the name; set here only, never edited afterwards.

    `data.visibility` says who opens it (K395.6), and `data.team_id` its
    team (K398.5): Team needs one (TeamRequired), Private may have one,
    Workspace drops it; the creator gives one of their teams, an Owner any
    (TeamNotAvailable). A person who creates a
    board is its creator, who manages its access with the Owners, and its
    first member, whatever the visibility: a private board never starts
    with nobody able to open it. An agent's board has neither.

    Over MCP (`credential` given) the board is always private, whatever
    `data.visibility`, and its creator and first member is the person
    behind the credential, whichever agent acts (K395.7, the owner), with no
    team: opening it to a team or the workspace is done on its Access page. A credential with no
    person of the workspace behind it (an agent token; a workspace token
    or OAuth connection whose person left or was deactivated, as K107 has
    it for OAuth) raises BoardNeedsAPerson and creates nothing, so no
    board starts with no member.

    Raises InvalidBoardName (domain) for a blank or oversized name,
    InvalidKeyPrefix unless the prefix is 1 to 5 letters A-Z,
    UnknownBoardTemplate for a template key that does not exist, and
    BoardNameAlreadyTaken (translated by the gateway) for a name already used
    in the same workspace, ignoring case. The database constraint is the one
    place that decides, so two concurrent requests cannot both win.
    """
    name = normalize_board_name(data.name)
    key_prefix = normalize_key_prefix(data.key_prefix, name)
    template = board_template(data.template)
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "create_board"):
            return board_gateway.get_board(
                workspace_id, event_gateway.get_result(event)["board_id"]
            )
        creator = _creator(workspace_id, actor, credential)
        visibility = data.visibility if credential is None else BoardVisibility.PRIVATE
        team_id = team_for(visibility, data.team_id if credential is None else None)
        if team_id is not None:
            if creator is None:
                raise TeamNotAvailable()
            _access.chosen_team(workspace_id, None, team_id, creator)
        board = board_gateway.create_board(
            workspace_id,
            name,
            key_prefix,
            visibility=visibility,
            team_id=team_id,
            created_by_id=creator,
        )
        if creator is not None:
            board_access_gateway.add_member(board.id, creator)
        columns = column_gateway.create_columns(board.id, template.columns)
        publish_change.execute(
            actor,
            DispatchEvent.BOARD_CREATED,
            workspace_id,
            Subject(kind=SubjectKind.BOARD, id=board.id, name=board.name),
            revision=board.revision,
            details={
                "template": template.key,
                "columns": [{"id": c.id, "name": c.name} for c in columns],
            },
            board_id=board.id,
            hint=McpHint(tool="get_board", arguments={"board_id": board.id}),
            credential=credential,
        )
        if event is not None:
            event_gateway.save_result(event, {"board_id": board.id})
        return board


def _creator(
    workspace_id: int, actor: Actor | None, credential: "AuthContext | None"
) -> int | None:
    """The person who creates the board: the one acting on the page, or
    the one behind an MCP credential. None for a page call with no person."""
    if credential is None:
        return actor.id if actor is not None and actor.kind is ActorKind.PERSON else None
    person = credential.person_id
    if person is None or not membership_gateway.is_active_member(workspace_id, person):
        raise BoardNeedsAPerson()
    return person

from collections.abc import Sequence
from dataclasses import asdict
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.boards.domain.archiving import check_archivable
from apps.boards.domain.card_fields import FieldInput, FieldSpec, FieldType, parse_fields
from apps.boards.domain.entities import UpdatedBoard
from apps.boards.domain.exceptions import BoardArchived, BoardChangeRequired
from apps.boards.domain.validators import normalize_board_name
from apps.boards.gateways import board_gateway, live_gateway
from apps.boards.usecases import _card_fields
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Payload, Subject
from apps.dispatches.usecases import close_board_deliveries, publish_change
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.events import AgentEvent
    from apps.boards.models import Board


@user_action("update_board")
def execute(
    workspace_id: int,
    board_id: int,
    name: str | None = None,
    *,
    archived: bool | None = None,
    fields: Sequence[FieldInput] | None = None,
    drop_old_values: bool = False,
    rotate_watch_url: bool = False,
    actor: Actor | None = None,
    event: "AgentEvent | None" = None,
) -> UpdatedBoard:
    """Rename, archive or unarchive a board of the caller's workspace (#12,
    K157), one call for the board's settings page and the MCP
    `update_board` tool.

    Mirror state (CLAUDE.md, "Idempotency"): the call names the final name
    and archived state, so a repeated call ends in the same state, answers
    changed: False and publishes nothing. Board changes have no timeline
    entry (#100): each one is published to the workspace webhook instead
    (`board.renamed`, `board.archived`, `board.unarchived`), and the open
    boards get the live signal once. `actor` (a person from the UI, the
    calling agent over MCP) is who the event names and who archived the
    board; None publishes a null actor.

    Archiving locks the workspace's active boards first, so two archives
    never both take its last two (LastActiveBoard), and an integration's
    delivery, which locks its board (apply_delivery), lands before the
    archive or sees it. It closes the board's pending deliveries
    (K157.3). An archived board takes only an unarchive (K157.4): the
    acting agent is checked, not the archived state, and a rename in the
    same call happens once it is active again.

    `fields` (K257) is the board's whole card-field list, in order, as
    set_board_fields writes it from Board settings; the answer carries
    the fields then. It is written after the rename and the unarchive.
    `drop_old_values` brings a removed field back as another type, without
    its old values (K444).

    `rotate_watch_url` (K284.2) gives the board a new watch key, so its
    old public version URL answers 404 from then on (a leaked link); the
    new URL is get_board_version's `watch_url`. Every call rotates again,
    so it always changes the board; `board.watch_url_rotated` goes to the
    workspace webhook, without the key. Not on an archived board.

    `event` (MCP) is recorded before the change, in the same transaction:
    a replay answers with the first call's result and changes nothing.

    Raises BoardChangeRequired with nothing to change,
    InvalidBoardName, BoardNotFound (also for a board of another
    workspace), BoardNameAlreadyTaken or ArchivedBoardHasName,
    LastActiveBoard, BoardArchived for a rename or fields on a board that
    stays archived, InvalidCardFields, CardFieldTypeChanged,
    RemovedFieldRetyped, or the
    acting-board errors.
    """
    if name is None and archived is None and fields is None and not rotate_watch_url:
        raise BoardChangeRequired()
    normalized = None if name is None else normalize_board_name(name)
    specs = None if fields is None else parse_fields(fields)
    with transaction.atomic():
        active_ids = board_gateway.lock_active_boards(workspace_id) if archived else []
        board = board_gateway.lock_board(workspace_id, board_id)
        if event is not None and not event_gateway.claim(event, "update_board"):
            return _replayed(board_id, event_gateway.get_result(event))
        check_acting_board.check_actor(actor, board_id)
        edits = normalized is not None or specs is not None or rotate_watch_url
        if edits and board.archived_at is not None and archived is not False:
            raise BoardArchived(board_id)
        final_name = normalized or board.name
        changed = archived is False and _unarchive(workspace_id, board, actor)
        if final_name != board.name:
            _rename(workspace_id, board, final_name, actor)
            changed = True
        if rotate_watch_url:
            _rotate_watch_key(workspace_id, board, final_name, actor)
            changed = True
        if specs is not None and _card_fields.apply(
            workspace_id, board_id, final_name, specs, actor, drop_old_values=drop_old_values
        ):
            changed = True
        if archived and _archive(workspace_id, board.pk, final_name, active_ids, actor):
            changed = True
        if changed:
            live_gateway.workspace_changed(workspace_id)
        # A rename of an archived board raised above: the board ends
        # archived exactly when the call archives it.
        result = UpdatedBoard(
            id=board_id, name=final_name, archived=bool(archived), changed=changed, fields=specs
        )
        if event is not None:
            event_gateway.save_result(event, _recorded(result))
        return result


def _recorded(result: UpdatedBoard) -> Payload:
    recorded: Payload = {"name": result.name, "archived": result.archived}
    recorded["changed"] = result.changed
    if result.fields is not None:
        recorded["fields"] = [asdict(field) for field in result.fields]
    return recorded


def _replayed(board_id: int, result: Payload) -> UpdatedBoard:
    # Results recorded before K157.5 hold only the name: a rename that
    # left the board active.
    fields = result.get("fields")
    return UpdatedBoard(
        id=board_id,
        name=str(result["name"]),
        archived=bool(result.get("archived", False)),
        changed=bool(result.get("changed", True)),
        fields=None if fields is None else tuple(_spec(field) for field in fields),
    )


def _spec(recorded: Payload) -> FieldSpec:
    return FieldSpec(
        key=str(recorded["key"]),
        name=str(recorded["name"]),
        type=FieldType(recorded["type"]),
        options=tuple(recorded["options"]),
        on_card=bool(recorded["on_card"]),
    )


def _rename(workspace_id: int, board: "Board", name: str, actor: Actor | None) -> None:
    board_gateway.rename_board(board.pk, name)
    details: Payload = {"from": board.name, "to": name}
    _publish(workspace_id, board.pk, name, actor, DispatchEvent.BOARD_RENAMED, details)


def _archive(
    workspace_id: int, board_id: int, name: str, active_ids: list[int], actor: Actor | None
) -> bool:
    """Archive an active board (compare and set): False when it already was."""
    check_archivable(active_ids, board_id)
    if not board_gateway.set_archived(board_id, actor):
        return False
    close_board_deliveries.execute(board_id)
    _publish(workspace_id, board_id, name, actor, DispatchEvent.BOARD_ARCHIVED, {})
    return True


def _unarchive(workspace_id: int, board: "Board", actor: Actor | None) -> bool:
    """Restore an archived board (compare and set): False when it was active."""
    if not board_gateway.clear_archived(board.pk):
        return False
    _publish(workspace_id, board.pk, board.name, actor, DispatchEvent.BOARD_UNARCHIVED, {})
    return True


def _rotate_watch_key(workspace_id: int, board: "Board", name: str, actor: Actor | None) -> None:
    # The board row is locked, so the compare and set cannot lose; the
    # webhook names no key: whoever holds the workspace webhook reads the
    # new URL over MCP, with access to the board.
    board_gateway.rotate_watch_key(board.pk, board.watch_key)
    hint = McpHint(tool="get_board_version", arguments={"board_id": board.pk})
    _publish(workspace_id, board.pk, name, actor, DispatchEvent.BOARD_WATCH_URL_ROTATED, {}, hint)


def _publish(
    workspace_id: int,
    board_id: int,
    name: str,
    actor: Actor | None,
    event: DispatchEvent,
    details: Payload,
    hint: McpHint | None = None,
) -> None:
    publish_change.execute(
        actor,
        event,
        workspace_id,
        Subject(kind=SubjectKind.BOARD, id=board_id, name=name),
        revision=board_gateway.bump_revision(board_id),
        details=details,
        board_id=board_id,
        hint=hint or McpHint(tool="get_board", arguments={"board_id": board_id}),
    )

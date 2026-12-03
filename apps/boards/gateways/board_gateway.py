import secrets
from collections.abc import Collection
from datetime import datetime
from typing import cast

from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.entities import ArchivedBoard
from apps.boards.domain.exceptions import (
    ArchivedBoardHasName,
    BoardNameAlreadyTaken,
    BoardNotFound,
)
from apps.boards.domain.watch import WATCH_KEY_BYTES
from apps.boards.models import Board
from apps.workspaces.domain.people import display_name


def create_board(
    workspace_id: int,
    name: str,
    key_prefix: str,
    *,
    visibility: BoardVisibility = BoardVisibility.WORKSPACE,
    team_id: int | None = None,
    created_by_id: int | None = None,
) -> Board:
    """Insert a board in a workspace, its card keys starting at
    "<key_prefix>1" (K68), open to whom `visibility` and `team_id` say
    (K398.5) and created by
    the person `created_by_id` (K395.6). Translates the unique-constraint
    violation into the domain exception so callers never see Django's
    IntegrityError.

    The inner atomic block keeps the outer transaction usable after the
    failed INSERT (Postgres aborts the transaction otherwise).
    """
    try:
        with transaction.atomic():
            return Board.objects.create(
                workspace_id=workspace_id,
                name=name,
                key_prefix=key_prefix,
                visibility=visibility.value,
                team_id=team_id,
                created_by_id=created_by_id,
            )
    except IntegrityError as exc:
        raise _name_taken(workspace_id, name) from exc


def rename_board(board_id: int, name: str) -> None:
    """Write a new name. Translates the unique-constraint violation, as
    create_board does, inside its own savepoint."""
    try:
        with transaction.atomic():
            Board.objects.filter(pk=board_id).update(name=name)
    except IntegrityError as exc:
        workspace_id = Board.objects.values_list("workspace_id", flat=True).get(pk=board_id)
        raise _name_taken(workspace_id, name) from exc


def _name_taken(workspace_id: int, name: str) -> BoardNameAlreadyTaken:
    """Which board holds the name decides the message: an archived board
    keeps its name reserved (K157, item 15)."""
    archived = Board.objects.filter(
        workspace_id=workspace_id, name__iexact=name, archived_at__isnull=False
    ).exists()
    return ArchivedBoardHasName() if archived else BoardNameAlreadyTaken()


def list_boards(
    workspace_id: int,
    name_contains: str = "",
    *,
    archived: bool = False,
    within: Collection[int] | None = None,
) -> list[Board]:
    """Boards of one workspace whose name contains `name_contains`, ignoring
    case; ordered by name (Board.Meta.ordering). Empty means every board.
    Active boards only, or only the archived ones (K157). Only the boards
    `within` when given (K395.2)."""
    boards = Board.objects.filter(
        workspace_id=workspace_id,
        name__icontains=name_contains,
        archived_at__isnull=not archived,
    )
    if within is not None:
        boards = boards.filter(pk__in=within)
    return list(boards)


def list_every_board(workspace_id: int, within: Collection[int]) -> list[Board]:
    """The workspace's boards among `within`, active and archived, by name,
    with their team in the same query (K403: the "Boards" area)."""
    boards = Board.objects.filter(workspace_id=workspace_id, pk__in=within)
    return list(boards.select_related("team"))


def list_archived_boards(
    workspace_id: int, within: Collection[int] | None = None
) -> list[ArchivedBoard]:
    """The workspace's archived boards, newest archived first, each with
    its tasks on the board (archived tasks left out) and who archived it,
    in a single query. Only those `within` when given (K395.4)."""
    boards = Board.objects.filter(workspace_id=workspace_id, archived_at__isnull=False)
    if within is not None:
        boards = boards.filter(pk__in=within)
    boards = (
        boards.select_related("archived_by_person", "archived_by_agent")
        .annotate(task_count=Count("tasks", filter=Q(tasks__archived_at__isnull=True)))
        .order_by("-archived_at", "-pk")
    )
    return [
        ArchivedBoard(
            id=board.pk,
            name=board.name,
            task_count=board.task_count,
            # Never None: the filter keeps archived boards only.
            archived_at=cast(datetime, board.archived_at),
            archived_by=_archiver_name(board),
        )
        for board in boards
    ]


def _archiver_name(board: Board) -> str:
    if board.archived_by_agent is not None:
        return board.archived_by_agent.name
    person = board.archived_by_person
    if person is not None:
        return display_name(person.first_name, person.last_name, person.get_username())
    return ""


def lock_active_boards(workspace_id: int) -> list[int]:
    """The ids of the workspace's active boards, row-locked in id order
    until the transaction ends. Archiving takes them first, so two archives
    in one workspace run one after the other and never both archive its
    last two boards (K157, item 14)."""
    return list(
        Board.objects.select_for_update()
        .filter(workspace_id=workspace_id, archived_at__isnull=True)
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def oldest_board(workspace_id: int, within: Collection[int] | None = None) -> Board | None:
    """The workspace's first board, None while it has none: where agents go
    until a board is named for them, and the playbook read or written
    without a board (K57). The first of the boards `within` when given
    (K395.2)."""
    boards = Board.objects.filter(workspace_id=workspace_id)
    if within is not None:
        boards = boards.filter(pk__in=within)
    return boards.order_by("created_at", "id").first()


def get_board(workspace_id: int, board_id: int) -> Board:
    """One board of a workspace. A board of another workspace is reported
    exactly like a missing one."""
    try:
        return Board.objects.get(pk=board_id, workspace_id=workspace_id)
    except Board.DoesNotExist as exc:
        raise BoardNotFound.in_workspace(board_id) from exc


def bump_revision(board_id: int) -> int:
    """Count one more published change of the board and return the new
    revision. The UPDATE row-locks it until the transaction ends."""
    Board.objects.filter(pk=board_id).update(revision=F("revision") + 1)
    return Board.objects.values_list("revision", flat=True).get(pk=board_id)


def take_task_number(board_id: int) -> tuple[str, int]:
    """The board's key prefix and the next task number, counted as taken
    (K68). The UPDATE row-locks the board until the transaction ends, so a
    concurrent create waits and reads the number after; a rollback gives
    the number back."""
    Board.objects.filter(pk=board_id).update(next_task_number=F("next_task_number") + 1)
    prefix, following = Board.objects.values_list("key_prefix", "next_task_number").get(pk=board_id)
    return prefix, following - 1


def lock_board(workspace_id: int, board_id: int) -> Board:
    """One board of a workspace, row-locked until the transaction ends, so
    two renames compare with the name the other committed. Raises
    BoardNotFound, also for a board of another workspace."""
    board = Board.objects.select_for_update().filter(pk=board_id, workspace_id=workspace_id).first()
    if board is None:
        raise BoardNotFound.in_workspace(board_id)
    return board


def set_archived(board_id: int, actor: Actor | None) -> bool:
    """Archive the board if it is active, stamping who did it, if anyone
    (compare and set, K157). False when it already was archived: the first
    stamp stays."""
    archiver = {}
    if actor is not None:
        archiver = {"archived_by_agent_id" if actor.is_agent else "archived_by_person_id": actor.id}
    updated = Board.objects.filter(pk=board_id, archived_at__isnull=True).update(
        archived_at=timezone.now(), **archiver
    )
    return updated == 1


def clear_archived(board_id: int) -> bool:
    """Restore the board if it is archived (compare and set). False when it
    already was active."""
    updated = Board.objects.filter(pk=board_id, archived_at__isnull=False).update(
        archived_at=None, archived_by_person=None, archived_by_agent=None
    )
    return updated == 1


def is_archived(board_id: int) -> bool:
    """Whether the board is archived: it then fires nothing (K157.3)."""
    return Board.objects.filter(pk=board_id, archived_at__isnull=False).exists()


def ensure_watch_key(board_id: int) -> str:
    """The board's watch key (K284), made on the first call. Compare and
    set: of two first calls at once, one key wins and both return it."""
    Board.objects.filter(pk=board_id, watch_key__isnull=True).update(
        watch_key=secrets.token_urlsafe(WATCH_KEY_BYTES)
    )
    return cast(str, Board.objects.values_list("watch_key", flat=True).get(pk=board_id))


def rotate_watch_key(board_id: int, current: str | None) -> bool:
    """Replace the board's watch key `current` (None: it has none yet) with
    a new random one (K284.2). Compare and set: False when the key is no
    longer `current`, and nothing changes."""
    rotated = Board.objects.filter(pk=board_id, watch_key=current).update(
        watch_key=secrets.token_urlsafe(WATCH_KEY_BYTES)
    )
    return rotated == 1


def watched_board(board_id: int) -> Board | None:
    """A board of any workspace, for its public version URL (K284): only
    what the URL checks is loaded. None when there is no such board."""
    return (
        Board.objects.only("workspace_id", "watch_key", "archived_at").filter(pk=board_id).first()
    )

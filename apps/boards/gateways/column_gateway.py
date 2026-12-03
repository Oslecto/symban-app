from collections.abc import Collection, Sequence

from django.db.models import F, Max

from apps.boards.models import Column


def create_columns(board_id: int, names: Sequence[str]) -> list[Column]:
    """Insert the columns of a board in order, positions 0..n-1."""
    return Column.objects.bulk_create(
        Column(board_id=board_id, name=name, position=position)
        for position, name in enumerate(names)
    )


def list_columns(board_id: int) -> list[Column]:
    """Columns of one board, left to right."""
    return list(Column.objects.filter(board_id=board_id).order_by("position"))


def lock_board_columns(board_id: int) -> list[Column]:
    """Every column of the board, row-locked until the transaction ends.

    Locked in id order, so two moves on one board queue up instead of
    deadlocking. A move touches two columns of one board; locking them all
    serializes moves per board.
    """
    return list(Column.objects.select_for_update().filter(board_id=board_id).order_by("pk"))


def next_position(board_id: int) -> int:
    """The position after the last column of the board (0 when empty).

    Call it after lock_board_columns, as its own statement: under READ
    COMMITTED it sees a column a concurrent add committed while this one
    waited for the lock, which the locking SELECT's snapshot does not.
    """
    last = Column.objects.filter(board_id=board_id).aggregate(last=Max("position"))["last"]
    return 0 if last is None else last + 1


def lock_column(workspace_id: int, column_id: int) -> Column | None:
    """The column, row-locked until the transaction ends, or None when it is
    not on a board of that workspace. Serializes position changes in it.
    """
    return (
        Column.objects.select_for_update()
        .filter(board__workspace_id=workspace_id, pk=column_id)
        .first()
    )


def set_trigger(column_id: int, is_trigger: bool) -> None:
    Column.objects.filter(pk=column_id).update(is_trigger=is_trigger)


def get_column(column_id: int) -> Column:
    return Column.objects.get(pk=column_id)


def find_column(workspace_id: int, column_id: int) -> Column | None:
    """The column, not locked, or None when it is not on a board of that
    workspace. Read it to learn the board, then lock the board's columns."""
    return Column.objects.filter(board__workspace_id=workspace_id, pk=column_id).first()


def create_column(board_id: int, name: str, position: int) -> Column:
    return Column.objects.create(board_id=board_id, name=name, position=position)


def rename_column(column_id: int, name: str) -> None:
    Column.objects.filter(pk=column_id).update(name=name)


def delete_column(column_id: int) -> None:
    """Delete the column row. Its tasks cascade, so the caller moves them
    out first."""
    Column.objects.filter(pk=column_id).delete()


def close_gap(board_id: int, position: int) -> None:
    """Shift the columns right of `position` one place left, keeping the
    board's positions contiguous after a removal."""
    Column.objects.filter(board_id=board_id, position__gt=position).update(
        position=F("position") - 1
    )


def set_positions(ordered_ids: Sequence[int]) -> None:
    """Give each column its index in `ordered_ids` as position. The unique
    (board, position) constraint is deferred, so the swaps may pass through
    duplicates until the commit."""
    columns = [Column(pk=column_id, position=index) for index, column_id in enumerate(ordered_ids)]
    Column.objects.bulk_update(columns, ["position"])


def bump_revision(column_id: int) -> int:
    """Count one more published change of the column and return the new
    revision. The UPDATE row-locks it until the transaction ends."""
    Column.objects.filter(pk=column_id).update(revision=F("revision") + 1)
    return Column.objects.values_list("revision", flat=True).get(pk=column_id)


def list_for_boards(board_ids: Collection[int]) -> list[Column]:
    """The columns of several boards, board by board, left to right. One
    query (K400: the work report reads each board's first and last)."""
    return list(Column.objects.filter(board_id__in=board_ids).order_by("board_id", "position"))

"""Archiving a board (K157): the rules that need no database."""

from collections.abc import Collection, Sequence

from apps.boards.domain.exceptions import LastActiveBoard


def is_archivable(active_board_ids: Collection[int], board_id: int) -> bool:
    """A workspace keeps at least one active board (K157, item 14): its
    agents and the app's home always have somewhere to go."""
    return any(active != board_id for active in active_board_ids)


def check_archivable(active_board_ids: Collection[int], board_id: int) -> None:
    """Raises LastActiveBoard unless `is_archivable`."""
    if not is_archivable(active_board_ids, board_id):
        raise LastActiveBoard()


def board_after(board_ids: Sequence[int], board_id: int) -> int | None:
    """Where a person goes once `board_id` is archived (K157, item 3): the
    board that follows it in the switcher's order, else the one before it,
    else the first. None when no other board is left."""
    others = [other for other in board_ids if other != board_id]
    if not others:
        return None
    if board_id not in board_ids:
        return others[0]
    # Without the archived board, the one that followed it moved to its index.
    index = board_ids.index(board_id)
    return others[index] if index < len(others) else others[-1]

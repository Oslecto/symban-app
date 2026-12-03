from apps.boards.domain.exceptions import InvalidBoardName

# Mirrors `Board.name` (max_length=80). The domain is the single place that
# rejects a bad name; the column limit is just a safety net.
MAX_BOARD_NAME_LENGTH = 80


def normalize_board_name(name: str) -> str:
    """Collapse internal whitespace and strip the ends.

    Raises InvalidBoardName when nothing is left or the result is too long.
    """
    normalized = " ".join(name.split())
    if not normalized:
        raise InvalidBoardName("Board name is required.")
    if len(normalized) > MAX_BOARD_NAME_LENGTH:
        raise InvalidBoardName(f"Board name must be at most {MAX_BOARD_NAME_LENGTH} characters.")
    return normalized

from apps.tasks.domain.exceptions import InvalidTaskPosition


def target_position(requested: int | None, size: int) -> int:
    """Where a moved task lands in a column holding `size` other tasks.

    None is the bottom. Past the end is the bottom too, like list.insert:
    an agent that asks for 99 in a short column means "last", and the
    positions must stay contiguous (0..size). Raises InvalidTaskPosition for
    a negative position.
    """
    if requested is None:
        return size
    if requested < 0:
        raise InvalidTaskPosition("Task position must be 0 or more.")
    return min(requested, size)

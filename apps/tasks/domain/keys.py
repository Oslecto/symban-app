"""A card's key (K68): given by the server when the task is created, never
changed afterwards. A board task takes the board's next number ("K72"); a
subtask created under a parent takes the parent's next one ("K72.1")."""

import re

_DASH = re.compile(r"\s+[\u2014\u2013-]\s+")


def board_task_key(prefix: str, number: int) -> str:
    return f"{prefix}{number}"


def subtask_key(parent_key: str, number: int) -> str:
    return f"{parent_key}.{number}"


def display_title(key: str, title: str) -> str:
    """The title as the screen shows it after the key: without a leading
    "<key> — " (em dash, en dash or hyphen), which cards written before K68
    carry. Only for display: the stored title and the tools keep it."""
    rest = title.removeprefix(key)
    match = _DASH.match(rest) if rest != title else None
    return rest[match.end() :] if match and rest[match.end() :] else title

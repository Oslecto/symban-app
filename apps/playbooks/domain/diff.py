from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import StrEnum


class LineKind(StrEnum):
    ADDED = "added"
    REMOVED = "removed"
    SAME = "same"


@dataclass(frozen=True)
class DiffHunk:
    """A run of consecutive lines of one kind, in reading order: what the
    version page draws (unchanged runs collapsed)."""

    kind: LineKind
    lines: tuple[str, ...]


@dataclass(frozen=True)
class LineChanges:
    """How many lines a version added and removed against the one before:
    an edited line counts once in each."""

    added: int
    removed: int


def diff_hunks(before: str, after: str) -> list[DiffHunk]:
    """A unified line diff: an edited run is its removed lines, then its
    added ones."""
    old, new = before.splitlines(), after.splitlines()
    # autojunk off: a playbook repeats lines ("- [ ]", blank lines) that the
    # heuristic would treat as junk and report as changed.
    matcher = SequenceMatcher(None, old, new, autojunk=False)
    hunks = []
    for tag, start_old, end_old, start_new, end_new in matcher.get_opcodes():
        if tag == "equal":
            hunks.append(DiffHunk(LineKind.SAME, tuple(old[start_old:end_old])))
            continue
        if end_old > start_old:
            hunks.append(DiffHunk(LineKind.REMOVED, tuple(old[start_old:end_old])))
        if end_new > start_new:
            hunks.append(DiffHunk(LineKind.ADDED, tuple(new[start_new:end_new])))
    return hunks


def line_changes(before: str, after: str) -> LineChanges:
    hunks = diff_hunks(before, after)
    return LineChanges(
        added=sum(len(h.lines) for h in hunks if h.kind is LineKind.ADDED),
        removed=sum(len(h.lines) for h in hunks if h.kind is LineKind.REMOVED),
    )

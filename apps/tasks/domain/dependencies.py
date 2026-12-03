"""Dependencies between cards (K212): "A depends on B" means A should only
be picked up once B is done. Both are tasks of the same board.

Done means "in the board's last column", the same done as subtasks (K54),
so a dependency that leaves that column blocks again. A task is blocked
while any of its dependencies is not done. A dependency archived from the
last column (Pronto keeps the newest 10) is over and leaves the card's
sight (K277); one archived elsewhere still shows and blocks.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from apps.tasks.domain.exceptions import (
    DependencyArchived,
    DependencyCycle,
    DependencyIsTheParent,
    DependencyOnAnotherBoard,
    TaskBlocked,
    TaskCannotDependOnItself,
    TooManyDependencies,
)

# The same ceiling the MCP tool's schema and the detail's picker show.
MAX_DEPENDENCIES = 10


@dataclass(frozen=True)
class DependencyEnd:
    """What the dependency rules need to know of one task."""

    id: int
    key: str
    board_id: int
    parent_id: int | None
    archived: bool


@dataclass(frozen=True)
class Dependency:
    """One task this task depends on, as the detail and get_task show it."""

    id: int
    key: str
    title: str
    column_id: int
    column_name: str
    done: bool


@dataclass(frozen=True)
class DependencyChange:
    """What setting a whole list changes, each side in the order given."""

    added: tuple[int, ...]
    removed: tuple[int, ...]

    def __bool__(self) -> bool:
        return bool(self.added or self.removed)


@dataclass(frozen=True)
class DependencyOption:
    """A task of the board as the "Add dependency…" picker weighs it."""

    id: int
    key: str
    title: str
    column_name: str
    column_position: int
    done: bool = False
    archived: bool = False


@dataclass(frozen=True)
class OptionGroup:
    """One column of the picker (an <optgroup>)."""

    column_name: str
    options: tuple[DependencyOption, ...]


def dependency_ids(ids: Iterable[int]) -> tuple[int, ...]:
    """The list as given, each id once, first place kept. Raises
    TooManyDependencies past MAX_DEPENDENCIES."""
    unique = tuple(dict.fromkeys(ids))
    if len(unique) > MAX_DEPENDENCIES:
        raise TooManyDependencies(MAX_DEPENDENCIES)
    return unique


def dependency_change(
    current: Sequence[int], wanted: Sequence[int], hidden: Collection[int] = ()
) -> DependencyChange:
    """The whole list replaces the current one (mirrored state): what is
    added and what is removed. A `hidden` dependency (done and archived,
    K277) is out of sight, so the list neither names nor drops it: its link
    stays for when the task is restored."""
    return DependencyChange(
        added=tuple(i for i in wanted if i not in current and i not in hidden),
        removed=tuple(i for i in current if i not in wanted and i not in hidden),
    )


def _reaches(edges: Mapping[int, Collection[int]], start: int, target: int) -> bool:
    """Whether `start` depends on `target`, directly or through others."""
    seen: set[int] = set()
    pending = [start]
    while pending:
        current = pending.pop()
        if current == target:
            return True
        if current not in seen:
            seen.add(current)
            pending.extend(edges.get(current, ()))
    return False


def check_dependency(
    task: DependencyEnd, dependency: DependencyEnd, edges: Mapping[int, Collection[int]]
) -> None:
    """Raises the InvalidTaskDependency that making `task` depend on
    `dependency` breaks: itself, another board, its own parent (which only
    reaches the last column after its subtasks), an archived task (it would
    block until restored) or a cycle. `edges` is the board's dependencies,
    task id → the ids it depends on."""
    if task.id == dependency.id:
        raise TaskCannotDependOnItself()
    if task.board_id != dependency.board_id:
        raise DependencyOnAnotherBoard()
    if dependency.archived:
        raise DependencyArchived(dependency.key)
    if task.parent_id == dependency.id:
        raise DependencyIsTheParent()
    if _reaches(edges, dependency.id, task.id):
        raise DependencyCycle(dependency.key, task.key)


def waiting_keys(dependencies: Sequence[Dependency]) -> tuple[str, ...]:
    """The keys of the dependencies not done yet, in the order added."""
    return tuple(dependency.key for dependency in dependencies if not dependency.done)


def is_blocked(dependencies: Sequence[Dependency]) -> bool:
    return bool(waiting_keys(dependencies))


def dependency_options(
    task: DependencyEnd, current_ids: Collection[int], board: Sequence[DependencyOption]
) -> tuple[OptionGroup, ...]:
    """What "Add dependency…" offers, one group per column left to right:
    the board's tasks but the task itself, its parent, the done, the
    archived and those it already depends on (check_dependency's rules
    still apply to the pick, a cycle included)."""
    left_out = {task.id, task.parent_id, *current_ids}
    offered = [o for o in board if o.id not in left_out and not o.done and not o.archived]
    groups: dict[tuple[int, str], list[DependencyOption]] = {}
    for option in sorted(offered, key=lambda o: o.column_position):
        groups.setdefault((option.column_position, option.column_name), []).append(option)
    return tuple(OptionGroup(name, tuple(rows)) for (_, name), rows in groups.items())


@dataclass(frozen=True)
class DependencyNotice:
    """What the board card's chip and the detail's banner say while the task
    is blocked (K212.3): the keys still open. Once every dependency is done
    there is no notice (K288): the card looks like one without any, and the
    detail's "Depends on" keeps them as history."""

    keys: tuple[str, ...]
    done_count: int
    total: int

    @property
    def names(self) -> str:
        return ", ".join(self.keys)

    @property
    def several(self) -> bool:
        return len(self.keys) > 1

    @property
    def chip(self) -> str:
        """ "Blocked by K230" or "Blocked by K231 · 1/2 done"."""
        tally = f" · {self.done_count}/{self.total} done" if self.total > 1 else ""
        return f"Blocked by {self.names}{tally}"


def dependency_notice(dependencies: Sequence[Dependency], *, done: bool) -> DependencyNotice | None:
    """The notice of a blocked task; None without an open dependency, and
    once the task itself is done (in the last column)."""
    open_keys = waiting_keys(dependencies)
    if done or not open_keys:
        return None
    return DependencyNotice(
        keys=open_keys,
        done_count=len(dependencies) - len(open_keys),
        total=len(dependencies),
    )


def check_move_right(
    task_key: str, dependencies: Sequence[Dependency], done_column_name: str
) -> None:
    """A blocked task does not move right (K212.2): raises TaskBlocked,
    naming what it waits for. Left and within its column stay free, so the
    caller only asks this for a move right."""
    waiting = waiting_keys(dependencies)
    if waiting:
        raise TaskBlocked(task_key, waiting, done_column_name)


def closed_column_ids(
    column_ids: Sequence[int], current_column_id: int, dependencies: Sequence[Dependency]
) -> frozenset[int]:
    """The columns "Move to" disables: those right of the task's, while it
    is blocked. `column_ids` is the board's, left to right."""
    if not is_blocked(dependencies):
        return frozenset()
    return frozenset(column_ids[column_ids.index(current_column_id) + 1 :])

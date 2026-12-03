"""'Waiting on you' across the workspace (#24): the tasks with an open
approval request. It counts tasks, not requests; with at most one open
request per task (K1.2) the two match, and a supersede keeps the count."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from apps.tasks.domain.cards import WaitingRequest


@dataclass(frozen=True)
class WaitingTask:
    """One waiting task, where it lives, its current open request and
    when that request was made (`asked_at`, K67)."""

    board_id: int
    board_name: str
    task_id: int
    task_key: str
    task_title: str
    request: WaitingRequest
    asked_at: datetime


@dataclass(frozen=True)
class WaitingOnYou:
    tasks: tuple[WaitingTask, ...]
    # K413 (D2): after for_person, what asked another person: not counted,
    # listed apart as "Asked others".
    asked_others: tuple[WaitingTask, ...] = ()

    def for_person(self, person_id: int) -> "WaitingOnYou":
        """ "Waiting on you" as this person sees it: what asks them or
        anyone, with what asks someone else apart."""
        mine = tuple(t for t in self.tasks if not t.request.asks_someone_else(person_id))
        others = tuple(t for t in self.tasks if t.request.asks_someone_else(person_id))
        return WaitingOnYou(tasks=mine, asked_others=self.asked_others + others)

    @property
    def count(self) -> int:
        return len(self.tasks)

    @property
    def count_by_board(self) -> dict[int, int]:
        """For the switcher's per-board badge; boards with none are absent."""
        return dict(Counter(task.board_id for task in self.tasks))

    def seen_from(self, board_id: int) -> "WaitingFromBoard":
        others: dict[int, list[WaitingTask]] = {}
        for task in self.tasks:
            if task.board_id != board_id:
                others.setdefault(task.board_id, []).append(task)
        return WaitingFromBoard(
            here=tuple(task for task in self.tasks if task.board_id == board_id),
            elsewhere=tuple(
                BoardWaiting(tasks[0].board_id, tasks[0].board_name, tuple(tasks))
                for tasks in others.values()
            ),
            asked_others=self.asked_others,
        )


@dataclass(frozen=True)
class BoardWaiting:
    """The waiting tasks of one board, oldest first."""

    board_id: int
    board_name: str
    tasks: tuple[WaitingTask, ...]

    @property
    def count(self) -> int:
        return len(self.tasks)


@dataclass(frozen=True)
class WaitingFromBoard:
    """'Waiting on you' as the top bar of one open board shows it (K161):
    that board's tasks apart, since only they are amber, and the other
    boards' grouped by board, each board where its oldest request puts it."""

    here: tuple[WaitingTask, ...]
    elsewhere: tuple[BoardWaiting, ...]
    # K413: every board's requests asking someone else, oldest first:
    # gray, never counted.
    asked_others: tuple[WaitingTask, ...] = ()

    @property
    def asked_others_count(self) -> int:
        return len(self.asked_others)

    @property
    def here_count(self) -> int:
        return len(self.here)

    @property
    def elsewhere_count(self) -> int:
        return sum(group.count for group in self.elsewhere)

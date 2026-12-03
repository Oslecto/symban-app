"""One task in full (#15): what the task modal shows and the MCP `get_task`
tool returns, so both read it through the same use case."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from apps.tasks.domain.cards import CardAssignee, WaitingRequest
from apps.tasks.domain.dependencies import (
    MAX_DEPENDENCIES,
    Dependency,
    DependencyNotice,
    dependency_notice,
    is_blocked,
)
from apps.tasks.domain.keys import display_title
from apps.tasks.domain.subtasks import (
    ParentRef,
    Progress,
    ProgressBar,
    Subtask,
    SubtaskGroup,
    archive_confirmation,
    modal_groups,
    offers_move_to_done,
    progress,
    progress_bar,
    progress_sentence,
)
from apps.tasks.domain.tags import TagData


@dataclass(frozen=True)
class TaskDetail:
    """A task with where it lives, who works on it (each agent with its
    status), its open approval request, if any, and its parent or its
    subtasks. Its timeline is read
    apart (list_activity), so it can be capped on its own."""

    id: int
    key: str
    board_id: int
    column_id: int
    column_name: str
    # None while archived (#20): the task keeps its column, not a place in it.
    position: int | None
    title: str
    description: str
    assignees: tuple[CardAssignee, ...] = ()
    waiting: WaitingRequest | None = None
    archived: bool = False
    # K158: the task's tags in board order. Empty when it has none.
    tags: tuple[TagData, ...] = ()
    # K54: a subtask names its parent; a parent lists its subtasks, archived
    # ones too, in creation order. Never both (one level deep).
    parent: ParentRef | None = None
    subtasks: tuple[Subtask, ...] = ()
    # K54.4: the parent's progress, for a subtask's breadcrumb; whether the
    # task is in the board's last column, and that column ("Move to").
    parent_progress: Progress | None = None
    done: bool = False
    done_column_id: int = 0
    done_column_name: str = ""
    # K70: as on TaskCard.
    last_activity_at: datetime | None = None
    idle: timedelta | None = None
    # K212: what it depends on, in the order added, and the keys of the
    # tasks on the board that depend on it.
    depends_on: tuple[Dependency, ...] = ()
    blocks: tuple[str, ...] = ()

    @property
    def blocked(self) -> bool:
        return is_blocked(self.depends_on)

    @property
    def dependency_notice(self) -> DependencyNotice | None:
        """The banner (K212.3): none in the last column, where it is done."""
        return dependency_notice(self.depends_on, done=self.done)

    @property
    def can_add_dependency(self) -> bool:
        return len(self.depends_on) < MAX_DEPENDENCIES

    @property
    def stalled(self) -> bool:
        return self.idle is not None

    @property
    def display_title(self) -> str:
        return display_title(self.key, self.title)

    @property
    def breadcrumb(self) -> str:
        """Above a subtask's title: "Subtask of K54 · 4/5 done"."""
        if self.parent is None or self.parent_progress is None:
            return ""
        done = f"{self.parent_progress.done}/{self.parent_progress.total} done"
        return f"Subtask of {self.parent.key} · {done}"

    @property
    def all_subtasks_done(self) -> bool:
        return offers_move_to_done(self.progress, done=self.done)

    @property
    def subtask_groups(self) -> tuple[SubtaskGroup, ...]:
        return modal_groups(self.subtasks)

    @property
    def progress_bar(self) -> ProgressBar:
        return progress_bar(self.subtasks)

    @property
    def progress_text(self) -> str:
        current = self.progress
        return progress_sentence(current) if current else ""

    @property
    def progress(self) -> Progress | None:
        return progress(self.subtasks)

    @property
    def archive_confirmation(self) -> str | None:
        return archive_confirmation(self.subtasks)

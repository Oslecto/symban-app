from collections.abc import Collection, Sequence
from typing import TYPE_CHECKING

from django.db.models import Exists, F, Max, OuterRef, Prefetch, Q, Subquery
from django.utils import timezone

from apps.tasks.domain.field_filters import TaskIds
from apps.tasks.domain.filters import NO_FILTER, TaskFilter
from apps.tasks.models import Activity, ApprovalRequest, Tag, Task, TaskAssignee

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from django.db.models import QuerySet


def next_position(column_id: int) -> int:
    """The position after the last task of the column (0 when empty)."""
    last = Task.objects.filter(column_id=column_id).aggregate(last=Max("position"))["last"]
    return 0 if last is None else last + 1


def create_task(
    column_id: int,
    title: str,
    description: str,
    position: int,
    parent_id: int | None = None,
    *,
    board_id: int,
    key: str,
) -> Task:
    """Insert a task; `board_id` is its column's (K68), which the database
    checks."""
    return Task.objects.create(
        column_id=column_id,
        board_id=board_id,
        key=key,
        title=title,
        description=description,
        position=position,
        parent_id=parent_id,
    )


# Archived tasks (no position) after the column's others, oldest archived first.
_BOARD_ORDER = (F("position").asc(nulls_last=True), "archived_at", "pk")


def _on_board(include_archived: bool) -> "QuerySet[Task]":
    tasks = Task.objects.all()
    return tasks if include_archived else tasks.filter(archived_at__isnull=True)


def _with_tag_filter(tasks: "QuerySet[Task]", tag_ids: Sequence[int]) -> "QuerySet[Task]":
    """Tasks carrying any of the tags. A subquery keeps one row per task:
    SELECT DISTINCT cannot ORDER BY the column's position on Postgres."""
    if not tag_ids:
        return tasks
    matching = Task.objects.filter(tags__in=list(tag_ids)).values("pk")
    return tasks.filter(pk__in=matching)


def _with_task_filter(
    tasks: "QuerySet[Task]", task_filter: TaskFilter, stalled_before: "datetime | None"
) -> "QuerySet[Task]":
    """The TaskFilter as EXISTS subqueries (K176): no row per assignee, no
    loop. Stalled (domain's is_stalled) is "some agent working, a timeline
    entry, none of them at or after `stalled_before`", which the use case
    sets: the stalled filter without it fails in the ORM (None value)."""
    agent_id, status = task_filter.assignee_agent_id, task_filter.agent_status
    if agent_id is not None or status is not None:
        # A person's status is always "none": only agents count.
        assignees = TaskAssignee.objects.filter(task=OuterRef("pk"), agent__isnull=False)
        if agent_id is not None:
            assignees = assignees.filter(agent_id=agent_id)
        if status is not None:
            assignees = assignees.filter(agent_status=status)
        tasks = tasks.filter(Exists(assignees))
    if task_filter.waiting is not None:
        waiting = Exists(ApprovalRequest.objects.filter(task=OuterRef("pk"), state="open"))
        tasks = tasks.filter(waiting if task_filter.waiting else ~waiting)
    if task_filter.stalled is not None:
        entries = Activity.objects.filter(task=OuterRef("pk"))
        stalled = (
            Exists(TaskAssignee.objects.filter(task=OuterRef("pk"), agent_status="working"))
            & Exists(entries)
            & ~Exists(entries.filter(created_at__gte=stalled_before))
        )
        tasks = tasks.filter(stalled if task_filter.stalled else ~stalled)
    if task_filter.assignee_person_id is not None:
        people = TaskAssignee.objects.filter(
            task=OuterRef("pk"), person_id=task_filter.assignee_person_id
        )
        tasks = tasks.filter(Exists(people))
    return _with_text(tasks, task_filter)


def _with_text(tasks: "QuerySet[Task]", task_filter: TaskFilter) -> "QuerySet[Task]":
    """K203.4's `q`: in the title, any case, or in the description too."""
    if task_filter.q is None:
        return tasks
    text = Q(title__icontains=task_filter.q)
    if task_filter.q_in_description:
        text |= Q(description__icontains=task_filter.q)
    return tasks.filter(text)


def _with_task_ids(tasks: "QuerySet[Task]", task_ids: TaskIds | None) -> "QuerySet[Task]":
    """K276's card field filter, which the use case turns into ids."""
    if task_ids is None:
        return tasks
    if task_ids.exclude:
        return tasks.exclude(pk__in=task_ids.ids)
    return tasks.filter(pk__in=task_ids.ids)


def _with_tags(tasks: "QuerySet[Task]") -> "QuerySet[Task]":
    """One query for every task's tags, in board order, instead of one per task."""
    return tasks.prefetch_related(Prefetch("tags", queryset=Tag.objects.order_by("position", "pk")))


def list_tasks(
    board_id: int,
    include_archived: bool = False,
    *,
    tag_ids: Sequence[int] = (),
    task_filter: TaskFilter = NO_FILTER,
    stalled_before: "datetime | None" = None,
    task_ids: TaskIds | None = None,
) -> list[Task]:
    """Tasks of one board, left to right by column position, then top to
    bottom. Column position, not column id: columns can be reordered.
    Archived tasks (#20) only when asked for, after each column's others.
    `tag_ids` keeps tasks carrying any of those tags, `task_filter` those
    it describes (K176), `task_ids` the card field filter's (K276)."""
    tasks = _with_tags(_on_board(include_archived).filter(column__board_id=board_id))
    tasks = _with_task_ids(_with_task_filter(tasks, task_filter, stalled_before), task_ids)
    return list(_with_tag_filter(tasks, tag_ids).order_by("column__position", *_BOARD_ORDER))


# What a compact task (K69) shows: everything but the description.
_COMPACT_FIELDS = ("id", "key", "title", "column_id", "position", "archived_at", "parent_id")


def list_tasks_after(
    board_id: int,
    column_id: int | None,
    include_archived: bool,
    after_id: int,
    count: int,
    *,
    compact: bool,
    top_level_only: bool = False,
    tag_ids: Sequence[int] = (),
    task_filter: TaskFilter = NO_FILTER,
    stalled_before: "datetime | None" = None,
    task_ids: TaskIds | None = None,
) -> list[Task]:
    """Up to `count` tasks of the board (of one column, if given) with an
    id above `after_id`, by id: one page of list_tasks (K69). `compact`
    leaves the description in the database. `top_level_only` keeps the
    tasks without a parent, domain's is_top_level as a query (K82).
    `tag_ids` keeps tasks carrying any of those tags, `task_filter` those
    it describes (K176), `task_ids` the card field filter's (K276)."""
    tasks = _on_board(include_archived).filter(column__board_id=board_id, pk__gt=after_id)
    if column_id is not None:
        tasks = tasks.filter(column_id=column_id)
    if top_level_only:
        tasks = tasks.filter(parent__isnull=True)
    tasks = _with_task_filter(_with_tag_filter(tasks, tag_ids), task_filter, stalled_before)
    tasks = _with_task_ids(tasks, task_ids)
    if compact:
        tasks = tasks.only(*_COMPACT_FIELDS)
    return list(_with_tags(tasks).order_by("pk")[:count])


def list_board_cards(
    board_id: int,
) -> list[tuple[Task, "datetime | None", str | None, str | None]]:
    """The board's tasks as list_tasks orders them, each with its parent
    (K54), the time of its newest timeline entry (K70) and that entry's
    actor kind and kind (K346), None without entries, in one query."""
    newest = Activity.objects.filter(task=OuterRef("pk")).order_by("-created_at", "-pk")
    tasks = (
        _on_board(include_archived=False)
        .filter(column__board_id=board_id)
        .select_related("parent")
        .annotate(
            last_activity_at=Max("activities__created_at"),
            newest_actor=Subquery(newest.values("actor_kind")[:1]),
            newest_kind=Subquery(newest.values("kind")[:1]),
        )
        .order_by("column__position", *_BOARD_ORDER)
    )
    return [(task, task.last_activity_at, task.newest_actor, task.newest_kind) for task in tasks]


def board_watch(
    board_id: int,
) -> list[tuple[int, str, str, int, "datetime | None", str | None, str | None, bool]]:
    """(id, key, title, column id, last activity, newest entry's actor kind,
    newest entry's kind, open approval) of every task on the board (not
    archived), in board order, in one query without loading the rows
    (K179). The three last-entry values are None without entries."""
    newest = Activity.objects.filter(task=OuterRef("pk")).order_by("-created_at", "-pk")
    open_request = ApprovalRequest.objects.filter(task=OuterRef("pk"), state="open")
    return list(
        _on_board(include_archived=False)
        .filter(column__board_id=board_id)
        .annotate(
            last_activity_at=Max("activities__created_at"),
            newest_actor=Subquery(newest.values("actor_kind")[:1]),
            newest_kind=Subquery(newest.values("kind")[:1]),
            waiting=Exists(open_request),
        )
        .order_by("column__position", *_BOARD_ORDER)
        .values_list(
            "pk",
            "key",
            "title",
            "column_id",
            "last_activity_at",
            "newest_actor",
            "newest_kind",
            "waiting",
        )
    )


def list_column_tasks(
    column_id: int,
    include_archived: bool = False,
    *,
    tag_ids: Sequence[int] = (),
    task_filter: TaskFilter = NO_FILTER,
    stalled_before: "datetime | None" = None,
    task_ids: TaskIds | None = None,
) -> list[Task]:
    """Tasks of one column, top to bottom; archived ones last, if asked for.
    `tag_ids` keeps tasks carrying any of those tags, `task_filter` those
    it describes (K176), `task_ids` the card field filter's (K276)."""
    tasks = _with_tags(_on_board(include_archived).filter(column_id=column_id))
    tasks = _with_task_ids(_with_task_filter(tasks, task_filter, stalled_before), task_ids)
    return list(_with_tag_filter(tasks, tag_ids).order_by(*_BOARD_ORDER))


def get_task(task_id: int) -> Task:
    return Task.objects.get(pk=task_id)


def find_task(workspace_id: int, task_id: int) -> Task | None:
    """The task, with its column loaded, or None when it is not on a board
    of that workspace."""
    return (
        Task.objects.select_related("column", "parent__column")
        .filter(column__board__workspace_id=workspace_id, pk=task_id)
        .first()
    )


def find_task_id_by_key(board_id: int, key: str) -> int | None:
    """The id of the board's task with that key (K68), or None."""
    return Task.objects.filter(board_id=board_id, key=key).values_list("pk", flat=True).first()


def lock_task(workspace_id: int, task_id: int) -> Task | None:
    """The task, row-locked until the transaction ends, or None when it is
    not on a board of that workspace."""
    return (
        Task.objects.select_for_update()
        .filter(column__board__workspace_id=workspace_id, pk=task_id)
        .first()
    )


def update_fields(task_id: int, changes: dict[str, str]) -> None:
    """Write the given title and/or description; a no-op when empty."""
    if changes:
        Task.objects.filter(pk=task_id).update(**changes)


def find_board_id(workspace_id: int, task_id: int) -> int | None:
    """The board of the task, or None when the task is not on a board of
    that workspace."""
    return (
        Task.objects.filter(column__board__workspace_id=workspace_id, pk=task_id)
        .values_list("column__board_id", flat=True)
        .first()
    )


def count_other_tasks(column_id: int, task_id: int) -> int:
    """How many tasks the column shows besides `task_id` (archived ones
    have no place in its order)."""
    return (
        Task.objects.filter(column_id=column_id, archived_at__isnull=True)
        .exclude(pk=task_id)
        .count()
    )


def place_task(task_id: int, column_id: int, position: int) -> Task:
    """Put the task at `position` of `column_id`, keeping both columns'
    positions contiguous: close the gap it leaves, open one where it lands.

    The caller holds the columns' locks and passes a position in
    0..count_other_tasks. The unique (column, position) constraint is
    deferred, so the shifts may pass through duplicates until the commit.
    """
    task = Task.objects.select_for_update().get(pk=task_id)
    others = Task.objects.exclude(pk=task_id)
    others.filter(column_id=task.column_id, position__gt=task.position).update(
        position=F("position") - 1
    )
    others.filter(column_id=column_id, position__gte=position).update(position=F("position") + 1)
    task.column_id = column_id
    task.position = position
    task.save(update_fields=["column", "position"])
    return task


def find_with_board(task_id: int) -> Task | None:
    """The task with its column and board loaded (one query), or None."""
    return Task.objects.select_related("column__board").filter(pk=task_id).first()


def count_column_tasks(column_id: int) -> int:
    return Task.objects.filter(column_id=column_id).count()


def append_column_tasks(from_column_id: int, to_column_id: int) -> list[int]:
    """Move every task of `from_column_id` to the bottom of `to_column_id`,
    in their order, archived ones too (they keep no position); return their
    ids, top to bottom then archived. The caller holds the board's column
    locks."""
    tasks = list_column_tasks(from_column_id, include_archived=True)
    start = next_position(to_column_id)
    for offset, task in enumerate(tasks):
        task.column_id = to_column_id
        # Archived tasks move with the column's others but stay out of order.
        if task.archived_at is None:
            task.position = start + offset
    Task.objects.bulk_update(tasks, ["column", "position"])
    return [task.id for task in tasks]


def archive_task(task_id: int, archived_with: int | None = None) -> None:
    """Take the task out of its column's order: no position, archived now,
    and, for a subtask archived with its parent (K54.2), that parent. The
    tasks below it move up one. The caller holds the board's column locks
    and checked the task is on the board."""
    task = Task.objects.select_for_update().get(pk=task_id)
    Task.objects.filter(column_id=task.column_id, position__gt=task.position).update(
        position=F("position") - 1
    )
    Task.objects.filter(pk=task_id).update(
        archived_at=timezone.now(), position=None, archived_with_id=archived_with
    )


def unarchive_task(task_id: int) -> None:
    """Put an archived task back at the bottom of its column, no longer
    tied to the parent it was archived with. The caller holds the board's
    column locks."""
    task = Task.objects.get(pk=task_id)
    Task.objects.filter(pk=task_id).update(
        archived_at=None, position=next_position(task.column_id), archived_with=None
    )


def list_unarchived_subtasks(task_id: int) -> list[Task]:
    """The task's subtasks still on the board, in creation order, with
    their columns loaded."""
    return list(
        Task.objects.filter(parent_id=task_id, archived_at__isnull=True)
        .select_related("column")
        .order_by("pk")
    )


def list_archived_with(task_id: int) -> list[Task]:
    """The subtasks archived together with the task (K54.2), in creation
    order, with their columns loaded."""
    return list(
        Task.objects.filter(archived_with_id=task_id).select_related("column").order_by("pk")
    )


def list_archived(board_id: int) -> list[Task]:
    """The board's archived tasks, newest archived first, column loaded."""
    return list(
        Task.objects.filter(column__board_id=board_id, archived_at__isnull=False)
        .select_related("column")
        .order_by("-archived_at", "-pk")
    )


def board_layout(
    board_id: int,
) -> list[tuple[int, int, int | None, "datetime | None", bool]]:
    """(id, column id, position, last activity, working) of every task of
    the board, archived ones included (position None), in id order, read in
    one query without loading the rows: where each task sits (K38), the time
    of its newest timeline entry (None with none) and whether some agent on
    it is working (K70)."""
    working = TaskAssignee.objects.filter(task=OuterRef("pk"), agent_status="working")
    return list(
        Task.objects.filter(column__board_id=board_id)
        .annotate(last_activity_at=Max("activities__created_at"), working=Exists(working))
        .order_by("pk")
        .values_list("pk", "column_id", "position", "last_activity_at", "working")
    )


def lock_tasks(workspace_id: int, task_ids: "Iterable[int]") -> dict[int, Task]:
    """The tasks of that workspace among `task_ids`, by id, each with its
    column loaded and row-locked until the transaction ends (only the task
    rows: columns keep the lock order the moves use). Locked in id order,
    so two calls on the same tasks queue up instead of deadlocking. Ids
    outside the workspace are missing from the result."""
    tasks = (
        Task.objects.select_for_update(of=("self",))
        .select_related("column")
        .filter(column__board__workspace_id=workspace_id, pk__in=list(task_ids))
        .order_by("pk")
    )
    return {task.pk: task for task in tasks}


def take_child_number(task_id: int) -> int:
    """The task's next subtask number, counted as taken (K68). The UPDATE
    row-locks the task until the transaction ends; a rollback gives the
    number back."""
    Task.objects.filter(pk=task_id).update(next_child_number=F("next_child_number") + 1)
    return Task.objects.values_list("next_child_number", flat=True).get(pk=task_id) - 1


def has_subtasks(task_id: int) -> bool:
    """Whether any task, archived ones included, has it as its parent."""
    return Task.objects.filter(parent_id=task_id).exists()


def set_parent(task_id: int, parent_id: int | None) -> None:
    """Link the task to another parent, or none. It no longer belongs to
    the parent it was archived with (K54.2): restoring that one leaves it."""
    Task.objects.filter(pk=task_id).update(parent_id=parent_id, archived_with=None)


def list_subtasks(task_id: int) -> list[Task]:
    """The task's subtasks, archived ones too, in creation order, with
    their columns loaded."""
    return list(Task.objects.filter(parent_id=task_id).select_related("column").order_by("pk"))


def list_board_subtasks(board_id: int) -> list[Task]:
    """Every subtask of the board, archived ones too, in creation order,
    with their columns loaded: what the parents' progress is made of."""
    return list(
        Task.objects.filter(column__board_id=board_id, parent__isnull=False)
        .select_related("column")
        .order_by("pk")
    )


def find_board_ids(workspace_id: int, task_ids: "Iterable[int]") -> dict[int, int]:
    """The board of each of `task_ids` on a board of that workspace, by task
    id, in one query; ids outside the workspace are missing (K177)."""
    rows = Task.objects.filter(
        column__board__workspace_id=workspace_id, pk__in=list(task_ids)
    ).values_list("pk", "column__board_id")
    return dict(rows)


def get_tasks(task_ids: "Sequence[int]") -> list[Task]:
    """The tasks, in the order given, each with its column loaded (K177)."""
    tasks = Task.objects.select_related("column").in_bulk(list(task_ids))
    return [tasks[task_id] for task_id in task_ids]


def in_progress(
    board_ids: Collection[int], edge_column_ids: Collection[int]
) -> list[tuple[int, int]]:
    """(card, board) of the cards of those boards not archived and in none
    of the edge columns (K400: work_reports.edge_column_ids). One query."""
    tasks = Task.objects.filter(board_id__in=board_ids, archived_at__isnull=True).exclude(
        column_id__in=edge_column_ids
    )
    return list(tasks.order_by("pk").values_list("pk", "board_id"))

from collections.abc import Mapping, Sequence
from typing import Protocol

from apps.boards.domain.exceptions import BoardError
from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.ports import (
    DomainErrors,
    TaskRecord,
    blocked_by_json,
    compact_task_json,
    domain_errors_as_tool_errors,
    last_activity_json,
    progress_json,
    task_json,
    task_tags_json,
)
from apps.tasks.domain.cards import CardAssignee
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.domain.filters import NO_FILTER, TaskFilter
from apps.tasks.domain.pages import MAX_PAGE_SIZE, MIN_PAGE_SIZE
from apps.tasks.domain.stalled import TaskActivity
from apps.tasks.domain.statuses import AgentStatus, parse_agent_status
from apps.tasks.domain.subtasks import Progress
from apps.tasks.usecases import (
    list_task_activity,
    list_task_assignees,
    list_task_blocked_by,
    list_task_fields,
    list_task_progress,
    list_tasks_page,
)
from apps.tasks.usecases import list_tasks as list_tasks_use_case


class ListTasks(Protocol):
    """The tasks of a board of the workspace, optionally of one column, by
    column and position. Raises a domain error for a board outside it."""

    def __call__(
        self,
        workspace_id: int,
        board_id: int,
        column_id: int | None,
        *,
        include_archived: bool,
        top_level_only: bool,
        tag_ids: Sequence[int] | None = None,
        task_filter: TaskFilter = NO_FILTER,
        field_filter: Mapping[str, object] | None = None,
    ) -> Sequence[TaskRecord]: ...


class TaskPageRecord(Protocol):
    @property
    def tasks(self) -> Sequence[TaskRecord]: ...

    @property
    def next_cursor(self) -> str | None: ...

    @property
    def has_more(self) -> bool: ...


class ListTasksPage(Protocol):
    """One page of those tasks by task id (K69), after `cursor`. Raises a
    domain error for a board outside the workspace or an invalid cursor."""

    def __call__(
        self,
        workspace_id: int,
        board_id: int,
        column_id: int | None,
        *,
        include_archived: bool,
        top_level_only: bool,
        compact: bool,
        limit: int | None,
        cursor: str | None,
        tag_ids: Sequence[int] | None = None,
        task_filter: TaskFilter = NO_FILTER,
        field_filter: Mapping[str, object] | None = None,
    ) -> TaskPageRecord: ...


class ListProgress(Protocol):
    """Each parent's progress on a board of the workspace, by task id (K54).
    Raises a domain error for a board outside it."""

    def __call__(self, workspace_id: int, board_id: int) -> Mapping[int, Progress]: ...


class ListActivity(Protocol):
    """Each task's last activity and whether it is stalled, on a board of
    the workspace, by task id (K70). Raises a domain error for a board
    outside it."""

    def __call__(self, workspace_id: int, board_id: int) -> Mapping[int, TaskActivity]: ...


class ListAssignees(Protocol):
    """Each task's people and agents on a board of the workspace, by task
    id (K203.4). Raises a domain error for a board outside it."""

    def __call__(
        self, workspace_id: int, board_id: int
    ) -> Mapping[int, Sequence[CardAssignee]]: ...


class ListFields(Protocol):
    """Each task's card field values on a board of the workspace, by task
    id; a task with none is left out (K257.2). Raises a domain error for a
    board outside it."""

    def __call__(self, workspace_id: int, board_id: int) -> Mapping[int, JSONObject]: ...


class ListBlockedBy(Protocol):
    """Each blocked task of a board of the workspace, by id: the keys it
    waits on (K212.3). Raises a domain error for a board outside it."""

    def __call__(self, workspace_id: int, board_id: int) -> Mapping[int, Sequence[str]]: ...


NO_ACTIVITY = TaskActivity(last_activity_at=None, stalled=False)


def fields_json(values: JSONObject | None) -> JSONObject:
    """A card's `fields`, only when it has some (K257.2), like blocked_by."""
    return {"fields": values} if values else {}


def _activity_json(activity: TaskActivity) -> JSONObject:
    return last_activity_json(activity.last_activity_at, stalled=activity.stalled)


INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "board_id": {"type": "integer", "minimum": 1, "description": "From list_boards."},
        "column_id": {"type": "integer", "minimum": 1, "description": "Only this column."},
        "include_archived": {
            "type": "boolean",
            "description": "Also archived tasks (archived: true), after each column's others.",
        },
        "top_level_only": {
            "type": "boolean",
            "description": ("Only tasks without a parent (features and standalone tasks)."),
        },
        "tag_ids": {
            "type": "array",
            "items": {"type": "integer", "minimum": 1},
            "description": ("Only tasks with any of these tags of this board (list_tags)."),
        },
        "assignee_agent_id": {
            "type": "integer",
            "minimum": 1,
            "description": "Only tasks with this agent of the board.",
        },
        "agent_status": {
            "type": "string",
            "enum": [status.value for status in AgentStatus],
            "description": "That agent's status, else any agent's.",
        },
        "assignee_person_id": {
            "type": "integer",
            "minimum": 1,
            "description": "Only tasks with this person.",
        },
        "fields": {
            "type": "object",
            "description": "By field key: {is: set|empty}, {in: [...]}, {has}, {min, max}.",
        },
        "q": {
            "type": "string",
            "minLength": 1,
            "description": "Title text, any case; description too unless compact.",
        },
        "waiting": {"type": "boolean", "description": "true: open approval request; false: none."},
        "stalled": {"type": "boolean", "description": "Stalled (true) or not (false)."},
        "compact": {
            "type": "boolean",
            "description": ("Leave out descriptions and progress. Recommended, with limit 100."),
        },
        "limit": {
            "type": "integer",
            "minimum": MIN_PAGE_SIZE,
            "maximum": MAX_PAGE_SIZE,
            "description": ("Page size, by task id; returns next_cursor and has_more."),
        },
        "cursor": {
            "type": "string",
            "minLength": 1,
            "description": ("next_cursor of the previous page; send the same other filters."),
        },
    },
    "required": ["board_id"],
    "additionalProperties": False,
}


def _task_filter(arguments: JSONObject) -> TaskFilter:
    """The K176 and K203.4 filters; the schema already checked agent_status.
    compact leaves the description out, so `q` does not search it either."""
    status = arguments.get("agent_status")
    return TaskFilter(
        arguments.get("assignee_agent_id"),
        None if status is None else parse_agent_status(status),
        arguments.get("waiting"),
        arguments.get("stalled"),
        arguments.get("assignee_person_id"),
        arguments.get("q"),
        q_in_description=not arguments.get("compact", False),
    )


def _assignee_json(assignee: CardAssignee) -> JSONObject:
    """Who is on a task, shorter than get_task's (K203.4)."""
    return {
        "kind": assignee.actor.kind.value,
        "id": assignee.actor.id,
        "name": assignee.name,
        "status": assignee.status.value,
    }


def build(
    list_tasks: ListTasks,
    list_page: ListTasksPage,
    list_progress: ListProgress,
    list_activity: ListActivity,
    list_assignees: ListAssignees,
    list_blocked_by: ListBlockedBy,
    list_fields: ListFields,
    domain_errors: DomainErrors,
) -> ReadTool:
    """The tool over any ListTasks, ListTasksPage, ListProgress,
    ListActivity, ListAssignees, ListBlockedBy and ListFields: the real use cases
    below, fakes in the unit tests."""

    def handler(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
        board_id, column_id = arguments["board_id"], arguments.get("column_id")
        include_archived = arguments.get("include_archived", False)
        compact = arguments.get("compact", False)
        top_level_only = arguments.get("top_level_only", False)
        tag_ids = arguments.get("tag_ids")
        task_filter = _task_filter(arguments)
        field_filter = arguments.get("fields")
        # Without limit and cursor, the answer is the one from before K69.
        paged = "limit" in arguments or "cursor" in arguments
        with domain_errors_as_tool_errors(domain_errors):
            if paged:
                page = list_page(
                    scope.workspace_id,
                    board_id,
                    column_id,
                    include_archived=include_archived,
                    top_level_only=top_level_only,
                    compact=compact,
                    limit=arguments.get("limit"),
                    cursor=arguments.get("cursor"),
                    tag_ids=tag_ids,
                    task_filter=task_filter,
                    field_filter=field_filter,
                )
                tasks = page.tasks
            else:
                tasks = list_tasks(
                    scope.workspace_id,
                    board_id,
                    column_id,
                    include_archived=include_archived,
                    top_level_only=top_level_only,
                    tag_ids=tag_ids,
                    task_filter=task_filter,
                    field_filter=field_filter,
                )
            # Progress costs queries per board, and compact leaves it out.
            progress = {} if compact else list_progress(scope.workspace_id, board_id)
            # One query per call, compact included (K70).
            activity = list_activity(scope.workspace_id, board_id)
            # One query per call too (K203.4).
            assignees = list_assignees(scope.workspace_id, board_id)
            # A fixed number per call, compact included (K212.3).
            blocked = list_blocked_by(scope.workspace_id, board_id)
            # One query per call, compact included (K257.2).
            fields = list_fields(scope.workspace_id, board_id)
        result: JSONObject = {
            "tasks": [
                {
                    **(
                        compact_task_json(task)
                        if compact
                        else {**task_json(task), "progress": progress_json(progress.get(task.id))}
                    ),
                    "tags": task_tags_json(task),
                    **_activity_json(activity.get(task.id, NO_ACTIVITY)),
                    "assignees": [_assignee_json(a) for a in assignees.get(task.id, ())],
                    **blocked_by_json(blocked.get(task.id, ())),
                    **fields_json(fields.get(task.id)),
                }
                for task in tasks
            ]
        }
        if paged:
            result |= {"next_cursor": page.next_cursor, "has_more": page.has_more}
        return result

    return ReadTool(
        name="list_tasks",
        description=(
            "A board's tasks by column and position, with assignees, parent_id, progress, "
            "last_activity_at, stalled and tags. "
            "Filters combine with AND."
        ),
        input_schema=INPUT_SCHEMA,
        handler=handler,
    )


TOOL = build(
    list_tasks_use_case.execute,
    list_tasks_page.execute,
    list_task_progress.execute,
    list_task_activity.execute,
    list_task_assignees.execute,
    list_task_blocked_by.execute,
    list_task_fields.execute,
    (BoardError, TaskError),
)
